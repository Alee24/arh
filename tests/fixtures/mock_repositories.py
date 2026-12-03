from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Dict, Tuple
from urllib.parse import parse_qs, urlparse


def make_minimal_pdf(body_lines: list[str]) -> bytes:
    """Create a real, valid multi-line PDF 1.4 document parseable by PyMuPDF and standard readers."""
    escaped = []
    for line in body_lines:
        clean = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        escaped.append(clean)

    stream_cmds = ["BT", "/F1 11 Tf", "50 750 Td", "14 TL"]
    for idx, txt in enumerate(escaped):
        if idx == 0:
            stream_cmds.append(f"({txt}) Tj")
        else:
            stream_cmds.append(f"T* ({txt}) Tj")
    stream_cmds.append("ET")
    stream_bytes = "\n".join(stream_cmds).encode("latin-1", errors="replace")

    objs = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"\nendstream\nendobj\n",
    ]

    header = b"%PDF-1.4\n"
    offsets = []
    body = bytearray(header)
    for obj in objs:
        offsets.append(len(body))
        body.extend(obj)

    xref_pos = len(body)
    body.extend(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets:
        body.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    body.extend(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(body)


PDF_THESIS_2018 = make_minimal_pdf([
    "University of Nairobi School of Computing",
    "Empirical Analysis of Distributed Consensus Algorithms in Academic Networks",
    "This thesis investigates fault tolerant consensus mechanisms designed for",
    "university institutional networks across East Africa in 2018. Experimental",
    "benchmarks demonstrate deterministic convergence under moderate packet loss",
    "and heterogeneous latency topologies across forty institutional nodes.",
    "Furthermore we evaluate storage overhead and replication durability over",
    "long running archival workloads with cryptographic verification checksums.",
    "References",
    "Lamport L. 1998 The Part Time Parliament ACM TOCS.",
])

PDF_THESIS_2020 = make_minimal_pdf([
    "University of Nairobi School of Computing",
    "Machine Learning Methods for Agricultural Yield Forecasting Using Remote Sensing",
    "We present a longitudinal evaluation of satellite vegetation indices and",
    "recurrent neural architectures trained on historical rainfall measurements",
    "from 2005 through 2020. Cross validation across agro ecological zones",
    "confirms substantial error reduction compared to classical regression baselines.",
    "Appendix A",
    "Supplementary calibration tables and sensor spectral bands.",
])

PDF_THESIS_2023 = make_minimal_pdf([
    "University of Nairobi School of Computing",
    "Modern Transformer Compression Techniques for Edge Deployment in 2023",
    "Quantization and structured pruning techniques enable low latency neural",
    "inference on constrained laboratory hardware while maintaining accuracy",
    "across multilingual academic classification benchmarks in modern settings.",
])


class MockRepositoryServer:
    """Real multi-protocol HTTP fixture server for automated testing of ARH adapters & download engine."""

    def __init__(self, mode: str = "dspace7") -> None:
        self.mode = mode
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url: str = ""

    def __enter__(self) -> "MockRepositoryServer":
        mode = self.mode

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                pass

            def _send(self, code: int, body: bytes, content_type: str = "application/json", extra_headers: Dict[str, str] | None = None):
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def _send_pdf_with_range(self, data: bytes):
                rng = self.headers.get("Range")
                if rng and rng.startswith("bytes="):
                    start_str = rng.replace("bytes=", "").split("-")[0]
                    start = int(start_str) if start_str else 0
                    if start >= len(data):
                        self._send(416, b"", "application/pdf")
                        return
                    sliced = data[start:]
                    self._send(
                        206,
                        sliced,
                        "application/pdf",
                        {
                            "Accept-Ranges": "bytes",
                            "Content-Range": f"bytes {start}-{len(data) - 1}/{len(data)}",
                        },
                    )
                else:
                    self._send(200, data, "application/pdf", {"Accept-Ranges": "bytes"})

            def do_HEAD(self):  # noqa: N802
                self.do_GET()

            def do_GET(self):  # noqa: N802
                parsed = urlparse(self.path)
                path = parsed.path
                qs = parse_qs(parsed.query)
                host_base = f"http://127.0.0.1:{self.server.server_address[1]}"

                if path == "/robots.txt":
                    self._send(200, b"User-agent: *\nDisallow: /private/\n", "text/plain")
                    return

                # Shared PDF / fake PDF endpoints
                if path == "/files/thesis_2018.pdf":
                    self._send_pdf_with_range(PDF_THESIS_2018)
                    return
                if path == "/files/thesis_2018_dup.pdf":
                    self._send_pdf_with_range(PDF_THESIS_2018)
                    return
                if path == "/files/thesis_2020.pdf":
                    self._send_pdf_with_range(PDF_THESIS_2020)
                    return
                if path == "/files/thesis_2023.pdf":
                    self._send_pdf_with_range(PDF_THESIS_2023)
                    return
                if path == "/files/fake_error.pdf":
                    self._send(200, b"<!DOCTYPE html><html><head><title>403 Access Denied</title></head><body>Login required</body></html>", "application/pdf")
                    return
                if path == "/files/thumb.jpg":
                    self._send(200, b"\xff\xd8\xff\xe0fakejpeg", "image/jpeg")
                    return

                if mode == "dspace7":
                    self._handle_dspace7(path, qs, host_base)
                elif mode == "dspace6":
                    self._handle_dspace6(path, qs, host_base)
                elif mode == "invenio":
                    self._handle_invenio(path, qs, host_base)
                elif mode == "oai":
                    self._handle_oai(path, qs, host_base)
                elif mode == "custom_web":
                    self._handle_custom_web(path, qs, host_base)
                else:
                    self._send(404, b"Not found", "text/plain")

            def _handle_dspace7(self, path: str, qs: dict, host_base: str):
                if path in {"/", "/home"}:
                    self._send(200, b"<html><head><title>University of Nairobi Repository</title></head><body>DSpace 7</body></html>", "text/html")
                    return
                if path == "/server/api":
                    self._send(200, json.dumps({
                        "dspaceVersion": "DSpace 7.6",
                        "dspaceName": "University of Nairobi Digital Repository",
                        "_links": {"communities": {"href": f"{host_base}/server/api/core/communities"}},
                    }).encode())
                    return
                if path == "/server/api/core/communities/search/top":
                    self._send(200, json.dumps({
                        "_embedded": {"communities": [{
                            "uuid": "comm-1",
                            "name": "School of Computing",
                            "handle": "11295/100",
                            "_links": {
                                "collections": {"href": f"{host_base}/server/api/core/communities/comm-1/collections"},
                                "subcommunities": {"href": f"{host_base}/server/api/core/communities/comm-1/subcommunities"},
                            },
                        }]},
                        "page": {"totalPages": 1},
                    }).encode())
                    return
                if path == "/server/api/core/communities/comm-1/subcommunities":
                    self._send(200, json.dumps({"_embedded": {"subcommunities": []}, "page": {"totalPages": 1}}).encode())
                    return
                if path == "/server/api/core/communities/comm-1/collections":
                    self._send(200, json.dumps({
                        "_embedded": {"collections": [{
                            "uuid": "coll-1",
                            "name": "Masters Theses",
                            "handle": "11295/101",
                            "archivedItemsCount": 4,
                        }]},
                        "page": {"totalPages": 1},
                    }).encode())
                    return
                if path == "/server/api/discover/search/objects":
                    page = int(qs.get("page", ["0"])[0])
                    all_items = [
                        {
                            "uuid": "item-1",
                            "handle": "11295/1001",
                            "lastModified": "2018-03-20T10:00:00Z",
                            "metadata": {
                                "dc.title": [{"value": "Distributed Consensus in Academic Networks"}],
                                "dc.contributor.author": [{"value": "Wanjiku, Grace"}],
                                "dc.contributor.advisor": [{"value": "Prof. Ochieng, David"}],
                                "dc.date.issued": [{"value": "2018-03-15"}],
                                "dc.date.accessioned": [{"value": "2018-03-20T10:00:00Z"}],
                                "dc.rights": [{"value": "Creative Commons Attribution 4.0 (CC-BY-4.0)"}],
                                "dc.rights.uri": [{"value": "https://creativecommons.org/licenses/by/4.0/"}],
                                "dc.language.iso": [{"value": "en"}],
                                "dc.type": [{"value": "Thesis"}],
                            },
                        },
                        {
                            "uuid": "item-2",
                            "handle": "11295/1002",
                            "lastModified": "2020-07-01T10:00:00Z",
                            "metadata": {
                                "dc.title": [{"value": "Agricultural Yield Forecasting Remote Sensing"}],
                                "dc.contributor.author": [{"value": "Kamau, Peter"}],
                                "dc.date.issued": [{"value": "2020"}],
                                "dc.date.submitted": [{"value": "2020-06-15"}],
                                "dc.rights": [{"value": "CC-BY 4.0"}],
                            },
                        },
                        {
                            "uuid": "item-3",
                            "handle": "11295/1003",
                            "lastModified": "2023-09-10T10:00:00Z",
                            "metadata": {
                                "dc.title": [{"value": "Transformer Compression Edge Hardware"}],
                                "dc.contributor.author": [{"value": "Amina, Hassan"}],
                                "dc.date.issued": [{"value": "2023-09-01"}],
                                "dc.rights": [{"value": "CC-BY 4.0"}],
                            },
                        },
                        {
                            "uuid": "item-4",
                            "handle": "11295/1004",
                            "lastModified": "2019-05-10T10:00:00Z",
                            "metadata": {
                                "dc.title": [{"value": "Duplicate and Broken Error Page Record"}],
                                "dc.contributor.author": [{"value": "Wanjiku, Grace"}],
                                "dc.date.issued": [{"value": "2019-05"}],
                                "dc.rights": [{"value": "CC-BY 4.0"}],
                            },
                        },
                    ]
                    # Paginate 2 per page to explicitly test pagination!
                    chunk = all_items[page * 2 : (page + 1) * 2]
                    self._send(200, json.dumps({
                        "_embedded": {
                            "searchResult": {
                                "_embedded": {"objects": [{"_embedded": {"indexableObject": it}} for it in chunk]},
                                "page": {"totalPages": 2, "number": page, "size": 2},
                            }
                        }
                    }).encode())
                    return
                if path.startswith("/server/api/core/items/") and path.endswith("/bundles"):
                    item_id = path.split("/")[-2]
                    self._send(200, json.dumps({
                        "_embedded": {
                            "bundles": [
                                {"uuid": f"bun-orig-{item_id}", "name": "ORIGINAL"},
                                {"uuid": f"bun-thumb-{item_id}", "name": "THUMBNAIL"},
                            ]
                        },
                        "page": {"totalPages": 1},
                    }).encode())
                    return
                if path.startswith("/server/api/core/bundles/") and path.endswith("/bitstreams"):
                    bun_id = path.split("/")[-2]
                    if bun_id.startswith("bun-thumb-"):
                        bits = [{"uuid": f"bs-{bun_id}", "name": "thumbnail.jpg", "mimeType": "image/jpeg", "_links": {"content": {"href": f"{host_base}/files/thumb.jpg"}}}]
                    elif bun_id.endswith("item-1"):
                        bits = [{"uuid": "bs-1", "name": "consensus_2018.pdf", "mimeType": "application/pdf", "sizeBytes": len(PDF_THESIS_2018), "_links": {"content": {"href": f"{host_base}/files/thesis_2018.pdf"}}}]
                    elif bun_id.endswith("item-2"):
                        bits = [{"uuid": "bs-2", "name": "agriculture_2020.pdf", "mimeType": "application/pdf", "sizeBytes": len(PDF_THESIS_2020), "_links": {"content": {"href": f"{host_base}/files/thesis_2020.pdf"}}}]
                    elif bun_id.endswith("item-3"):
                        bits = [{"uuid": "bs-3", "name": "transformer_2023.pdf", "mimeType": "application/pdf", "sizeBytes": len(PDF_THESIS_2023), "_links": {"content": {"href": f"{host_base}/files/thesis_2023.pdf"}}}]
                    else:
                        bits = [
                            {"uuid": "bs-4a", "name": "dup_copy.pdf", "mimeType": "application/pdf", "sizeBytes": len(PDF_THESIS_2018), "_links": {"content": {"href": f"{host_base}/files/thesis_2018_dup.pdf"}}},
                            {"uuid": "bs-4b", "name": "broken_login_page.pdf", "mimeType": "application/pdf", "_links": {"content": {"href": f"{host_base}/files/fake_error.pdf"}}},
                        ]
                    self._send(200, json.dumps({"_embedded": {"bitstreams": bits}, "page": {"totalPages": 1}}).encode())
                    return
                self._send(404, b"{}", "application/json")

            def _handle_dspace6(self, path: str, qs: dict, host_base: str):
                if path == "/":
                    self._send(200, b"<html><head><title>Legacy DSpace 6 University</title></head><body>DSpace 6</body></html>", "text/html")
                elif path == "/rest/status":
                    self._send(200, json.dumps({"okay": True, "apiVersion": "6.3"}).encode())
                elif path == "/rest/communities/top-communities":
                    self._send(200, json.dumps([{"uuid": "c6-1", "name": "Faculty of Science", "handle": "12345/1"}]).encode())
                elif path == "/rest/communities/c6-1/collections":
                    self._send(200, json.dumps([{"uuid": "col6-1", "name": "Physics Dissertations", "handle": "12345/2", "numberItems": 1}]).encode())
                elif path == "/rest/communities/c6-1/communities":
                    self._send(200, b"[]")
                elif path == "/rest/collections/col6-1/items":
                    offset = int(qs.get("offset", ["0"])[0])
                    if offset > 0:
                        self._send(200, b"[]")
                    else:
                        self._send(200, json.dumps([{
                            "uuid": "i6-1",
                            "handle": "12345/99",
                            "metadata": [
                                {"key": "dc.title", "value": "Quantum Optics Thesis"},
                                {"key": "dc.contributor.author", "value": "Njoroge, Samuel"},
                                {"key": "dc.date.issued", "value": "2017-08-12"},
                            ],
                            "bitstreams": [{"uuid": "b6-1", "name": "optics.pdf", "bundleName": "ORIGINAL", "mimeType": "application/pdf", "retrieveLink": "/files/thesis_2018.pdf"}],
                        }]).encode())
                else:
                    self._send(404, b"{}")

            def _handle_invenio(self, path: str, qs: dict, host_base: str):
                if path == "/":
                    self._send(200, b"<html><head><title>Open InvenioRDM Archive</title></head><body>InvenioRDM</body></html>", "text/html")
                elif path == "/api/communities":
                    self._send(200, json.dumps({"hits": {"hits": [{"id": "inv-comm-1", "slug": "cs-dept", "metadata": {"title": "Computer Science"}}]}}).encode())
                elif path in {"/api/records", "/api/communities/cs-dept/records"}:
                    self._send(200, json.dumps({
                        "hits": {
                            "hits": [{
                                "id": "rec-101",
                                "created": "2019-04-02T12:00:00Z",
                                "updated": "2019-04-03T12:00:00Z",
                                "metadata": {
                                    "title": "InvenioRDM Archival Paper",
                                    "publication_date": "2019-04-01",
                                    "creators": [{"person_or_org": {"name": "Doe, Jane"}}],
                                    "rights": [{"id": "cc-by-4.0", "title": {"en": "CC-BY 4.0"}}],
                                },
                                "files": {
                                    "entries": {
                                        "paper.pdf": {
                                            "id": "f1",
                                            "key": "paper.pdf",
                                            "mimetype": "application/pdf",
                                            "size": len(PDF_THESIS_2020),
                                            "links": {"content": f"{host_base}/files/thesis_2020.pdf"},
                                        }
                                    }
                                },
                            }]
                        }
                    }).encode())
                else:
                    self._send(404, b"{}")

            def _handle_oai(self, path: str, qs: dict, host_base: str):
                if path == "/":
                    self._send(200, b"<html><head><title>OAI University Archive</title></head><body>Archive</body></html>", "text/html")
                elif path == "/oai/request":
                    verb = (qs.get("verb") or [""])[0]
                    if verb == "Identify":
                        xml = '<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><Identify><repositoryName>OAI University</repositoryName></Identify></OAI-PMH>'
                    elif verb == "ListSets":
                        xml = '<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"><ListSets><set><setSpec>eng:theses</setSpec><setName>Engineering Theses</setName></set></ListSets></OAI-PMH>'
                    elif verb == "ListRecords":
                        tok = (qs.get("resumptionToken") or [""])[0]
                        if not tok:
                            xml = f'''<?xml version="1.0"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
    <record>
      <header><identifier>oai:uni:1</identifier><datestamp>2019-02-10</datestamp><setSpec>eng:theses</setSpec></header>
      <metadata>
        <oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <dc:title>OAI-PMH Page One Thesis</dc:title>
          <dc:creator>Mwangi, Alice</dc:creator>
          <dc:date>2019-02-01</dc:date>
          <dc:identifier>{host_base}/files/thesis_2018.pdf</dc:identifier>
        </oai_dc:dc>
      </metadata>
    </record>
    <resumptionToken>page2</resumptionToken>
  </ListRecords>
</OAI-PMH>'''
                        else:
                            xml = f'''<?xml version="1.0"?>
<OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/">
  <ListRecords>
    <record>
      <header><identifier>oai:uni:2</identifier><datestamp>2020-05-12</datestamp><setSpec>eng:theses</setSpec></header>
      <metadata>
        <oai_dc:dc xmlns:oai_dc="http://www.openarchives.org/OAI/2.0/oai_dc/" xmlns:dc="http://purl.org/dc/elements/1.1/">
          <dc:title>OAI-PMH Page Two Thesis</dc:title>
          <dc:creator>Otieno, Brian</dc:creator>
          <dc:date>2020-05</dc:date>
          <dc:identifier>{host_base}/files/thesis_2020.pdf</dc:identifier>
        </oai_dc:dc>
      </metadata>
    </record>
  </ListRecords>
</OAI-PMH>'''
                    else:
                        xml = '<?xml version="1.0"?><OAI-PMH xmlns="http://www.openarchives.org/OAI/2.0/"/>'
                    self._send(200, xml.encode(), "application/xml")
                else:
                    self._send(404, b"Not found", "text/plain")

            def _handle_custom_web(self, path: str, qs: dict, host_base: str):
                if path == "/sitemap.xml":
                    xml = f'<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{host_base}/paper/1</loc></url></urlset>'
                    self._send(200, xml.encode(), "application/xml")
                elif path == "/":
                    self._send(200, f'<html><head><title>Custom Academic Archive</title></head><body><a href="/collection/cs">Computer Science Collection</a></body></html>'.encode(), "text/html")
                elif path == "/collection/cs":
                    self._send(200, b'<html><head><title>CS Collection</title></head><body><a href="/paper/1">Paper 1</a></body></html>', "text/html")
                elif path == "/paper/1":
                    html = f'''<html><head>
<title>Custom Institutional Research Paper</title>
<meta name="citation_title" content="Custom Institutional Research Paper"/>
<meta name="citation_author" content="Dr. Sarah Mutua"/>
<meta name="citation_publication_date" content="2018-11-20"/>
<meta name="citation_pdf_url" content="{host_base}/files/thesis_2018.pdf"/>
</head><body><h1>Custom Institutional Research Paper</h1><a href="/files/thesis_2018.pdf">Download PDF</a></body></html>'''
                    self._send(200, html.encode(), "text/html")
                else:
                    self._send(404, b"Not found", "text/plain")

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args):
        if self._server:
            self._server.shutdown()
            self._server.server_close()
