from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.core.config import get_settings
from backend.app.core.security import create_access_token
from backend.app.db.session import SessionLocal
from backend.app.main import app
from backend.app.models.models import (
    AcademicSubmission,
    DocumentFile,
    HarvestCampaign,
    Institution,
    Repository,
    User,
)
from backend.app.services.streaming_zip import StreamingZip64Builder
from backend.app.services.thesis_bundle_exporter import THESIS_BUNDLE_ZIP_NAME


def _seed_streaming_download_fixture(tmp_path: Path):
    settings = get_settings()
    data_root = settings.data_dir.resolve()
    sub_dir = data_root / f"test_stream_{tmp_path.name}"
    sub_dir.mkdir(parents=True, exist_ok=True)

    pdf1 = sub_dir / "uon_2018_thesis.pdf"
    pdf2 = sub_dir / "strathmore_2019_project.pdf"
    img_junk = sub_dir / "cover_thumb.jpg"

    pdf1.write_bytes(b"%PDF-1.4\n" + (b"UoN academic thesis body prose. " * 2048))
    pdf2.write_bytes(b"%PDF-1.4\n" + (b"Strathmore empirical research prose. " * 1500))
    img_junk.write_bytes(b"\xff\xd8\xff\xe0JFIF_IMAGE_SHOULD_BE_EXCLUDED")

    db = SessionLocal()
    try:
        user = db.query(User).first()
        if not user:
            user = User(
                email="stream_tester@example.com",
                full_name="Stream Tester",
                hashed_password="x",
                role="admin",
                is_active=True,
            )
            db.add(user)
            db.flush()

        inst = Institution(name=f"University of Nairobi {tmp_path.name}", country="Kenya")
        db.add(inst)
        db.flush()

        repo = Repository(
            institution_id=inst.id,
            institution_canonical="University of Nairobi",
            name="UoN Stream Test Repo",
            entry_url=f"https://erepository.uonbi.ac.ke/{tmp_path.name}",
            base_url=f"https://erepository.uonbi.ac.ke/{tmp_path.name}",
            normalized_base_url=f"https://erepository.uonbi.ac.ke/{tmp_path.name}",
            platform_type="dspace_7_8",
            discovery_strategy="rest_api",
        )
        db.add(repo)
        db.flush()

        sub1 = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"stream-1-{tmp_path.name}",
            handle="11295/500001",
            title="Determinants of Financial Inclusion in Kenya",
            discipline_stratum="Business & Economics",
            doc_type_normalized="Master's Thesis",
            repo_year=2018,
            year_verified=2018,
            is_academic_scholarly=True,
            submission_url="https://erepository.uonbi.ac.ke/handle/11295/500001",
        )
        sub2 = AcademicSubmission(
            repository_id=repo.id,
            external_id=f"stream-2-{tmp_path.name}",
            handle="11295/500002",
            title="Machine Learning Diagnostics in Kenyan Health Systems",
            discipline_stratum="Computing & Engineering",
            doc_type_normalized="Doctoral Dissertation",
            repo_year=2019,
            year_verified=2019,
            is_academic_scholarly=True,
            submission_url="https://erepository.uonbi.ac.ke/handle/11295/500002",
        )
        db.add_all([sub1, sub2])
        db.flush()

        df1 = DocumentFile(
            submission_id=sub1.id,
            repository_id=repo.id,
            original_filename=pdf1.name,
            download_url="https://erepository.uonbi.ac.ke/bitstreams/1/content",
            mime_type="application/pdf",
            detected_format="pdf",
            download_status="completed",
            local_path=str(pdf1),
            file_size_bytes=pdf1.stat().st_size,
            eligibility_status="INCLUDED",
        )
        df2 = DocumentFile(
            submission_id=sub2.id,
            repository_id=repo.id,
            original_filename=pdf2.name,
            download_url="https://erepository.uonbi.ac.ke/bitstreams/2/content",
            mime_type="application/pdf",
            detected_format="pdf",
            download_status="completed",
            local_path=str(pdf2),
            file_size_bytes=pdf2.stat().st_size,
            eligibility_status="EXCLUDED",
            exclusion_reason="SHORT_BODY_PROSE",
        )
        df_img = DocumentFile(
            submission_id=sub1.id,
            repository_id=repo.id,
            original_filename=img_junk.name,
            download_url="https://erepository.uonbi.ac.ke/bitstreams/3/content",
            mime_type="image/jpeg",
            detected_format="jpg",
            download_status="completed",
            local_path=str(img_junk),
            file_size_bytes=img_junk.stat().st_size,
        )
        db.add_all([df1, df2, df_img])
        db.flush()

        # Pre-built cached thesis bundle ZIP for instant download test
        bundle_dir = sub_dir / "msc_bundle"
        bundle_dir.mkdir(parents=True, exist_ok=True)
        bundle_zip = bundle_dir / THESIS_BUNDLE_ZIP_NAME
        with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("validated_corpus_manifest.csv", "doc_id,institution\nKE_DOC_0001,University of Nairobi\n")

        camp = HarvestCampaign(
            name=f"Kenya Stream Campaign {tmp_path.name}",
            status="completed",
            min_year=2014,
            max_year=2020,
            target_total_docs=200,
            repository_ids=[repo.id],
            export_bundle_path=str(bundle_zip),
            created_by_user_id=user.id,
        )
        db.add(camp)
        db.commit()

        token = create_access_token(subject=str(user.id), role=user.role)
        return {
            "token": token,
            "repo_id": repo.id,
            "campaign_id": camp.id,
            "df1_id": df1.id,
            "df2_id": df2.id,
            "pdf1_bytes": pdf1.read_bytes(),
            "pdf2_bytes": pdf2.read_bytes(),
        }
    finally:
        db.close()


def test_streaming_zip64_standard_and_forced_zip64_exact_content_length(tmp_path: Path):
    f1 = tmp_path / "doc_one.pdf"
    f2 = tmp_path / "utf8_naïve_thesis_2018.pdf"
    b1 = b"%PDF-1.4\n" + (b"Alpha Beta Gamma 2018! " * 6000)
    b2 = b"%PDF-1.4\n" + (b"Delta Epsilon Zeta 2019! " * 4000)
    f1.write_bytes(b1)
    f2.write_bytes(b2)

    # 1. Standard 32-bit ZIP stream
    builder_std = StreamingZip64Builder.from_paths(
        [(f1, "University_of_Nairobi/2018/doc_one.pdf"), (f2, "Strathmore/2019/utf8_naïve_thesis_2018.pdf")],
        chunk_size=65536,
    )
    raw_std = b"".join(builder_std.iter_sync())
    assert len(raw_std) == builder_std.total_size
    with zipfile.ZipFile(io.BytesIO(raw_std)) as zf:
        assert zf.testzip() is None
        assert zf.read("University_of_Nairobi/2018/doc_one.pdf") == b1
        assert zf.read("Strathmore/2019/utf8_naïve_thesis_2018.pdf") == b2

    # 2. Forced ZIP64 mode (simulating > 4 GiB files/offsets via low threshold)
    builder_z64 = StreamingZip64Builder.from_paths(
        [(f1, "big/doc_one.pdf"), (f2, "big/utf8_naïve_thesis_2018.pdf")],
        chunk_size=65536,
        zip64_limit=1024,  # force ZIP64 headers, descriptors, CD extras, and EOCD64
        zip64_count_limit=1,
    )
    raw_z64 = b"".join(builder_z64.iter_sync())
    assert len(raw_z64) == builder_z64.total_size
    with zipfile.ZipFile(io.BytesIO(raw_z64)) as zf:
        assert zf.testzip() is None
        assert zf.read("big/doc_one.pdf") == b1
        assert zf.read("big/utf8_naïve_thesis_2018.pdf") == b2


def test_document_library_and_campaign_streaming_download_endpoints(tmp_path: Path):
    fx = _seed_streaming_download_fixture(tmp_path)
    headers = {"Authorization": f"Bearer {fx['token']}"}

    with TestClient(app) as client:
        # 1. Single document signed token + native download
        r_tok = client.post(f"/api/documents/{fx['df1_id']}/download-token", headers=headers)
        assert r_tok.status_code == 200
        tok_data = r_tok.json()
        r_single = client.get(tok_data["download_url"])  # no Authorization header needed!
        assert r_single.status_code == 200
        assert r_single.content == fx["pdf1_bytes"]

        # 2. Document Library bulk streaming ticket (download_all_matching=True) -> excludes JPG!
        r_tkt = client.post(
            "/api/documents/download-ticket",
            headers=headers,
            json={
                "download_all_matching": True,
                "repository_id": fx["repo_id"],
                "preserve_folders": True,
            },
        )
        assert r_tkt.status_code == 200
        tkt = r_tkt.json()
        assert tkt["file_count"] == 2
        assert tkt["estimated_zip_bytes"] > len(fx["pdf1_bytes"]) + len(fx["pdf2_bytes"])

        r_zip = client.get(tkt["download_url"])
        assert r_zip.status_code == 200
        assert int(r_zip.headers["content-length"]) == len(r_zip.content)
        assert r_zip.headers.get("x-accel-buffering") == "no"
        with zipfile.ZipFile(io.BytesIO(r_zip.content)) as zf:
            assert zf.testzip() is None
            names = zf.namelist()
            assert len(names) == 2
            assert not any(n.endswith(".jpg") for n in names)

        # 3. Campaign PDF download ticket (scope=included -> only INCLUDED df1; scope=all_downloaded -> both PDFs)
        r_c_inc = client.post(
            f"/api/campaigns/{fx['campaign_id']}/download-documents-ticket",
            headers=headers,
            json={"scope": "included"},
        )
        assert r_c_inc.status_code == 200
        c_inc = r_c_inc.json()
        assert c_inc["file_count"] == 1
        r_c_inc_zip = client.get(c_inc["download_url"])
        assert r_c_inc_zip.status_code == 200
        assert int(r_c_inc_zip.headers["content-length"]) == len(r_c_inc_zip.content)
        with zipfile.ZipFile(io.BytesIO(r_c_inc_zip.content)) as zf:
            assert zf.testzip() is None
            assert len(zf.namelist()) == 1
            assert zf.namelist()[0].startswith("University_of_Nairobi/2018/")

        r_c_all = client.post(
            f"/api/campaigns/{fx['campaign_id']}/download-documents-ticket",
            headers=headers,
            json={"scope": "all_downloaded"},
        )
        assert r_c_all.status_code == 200
        assert r_c_all.json()["file_count"] == 2

        # 4. All-campaigns download ticket
        r_all_c = client.post(
            "/api/campaigns/download-all-documents-ticket",
            headers=headers,
            json={"scope": "included"},
        )
        assert r_all_c.status_code == 200
        assert r_all_c.json()["file_count"] >= 1

        # 5. Instant cached MSc Thesis Bundle download link (<10ms, zero rebuild!)
        r_blink = client.get(f"/api/campaigns/{fx['campaign_id']}/bundle-download-link", headers=headers)
        assert r_blink.status_code == 200
        blink = r_blink.json()
        assert blink["cached"] is True
        r_bzip = client.get(blink["download_url"])
        assert r_bzip.status_code == 200
        with zipfile.ZipFile(io.BytesIO(r_bzip.content)) as zf:
            assert "validated_corpus_manifest.csv" in zf.namelist()
