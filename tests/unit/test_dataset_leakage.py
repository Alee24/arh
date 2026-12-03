from __future__ import annotations

from backend.app.services.dataset_service import (
    assign_leakage_free_splits,
    clean_academic_text,
    compute_simhash,
    hamming_distance,
)


def test_text_cleaning_strips_repetitive_headers_references_and_appendices():
    pages = [
        "Journal of Academic Computing - Vol 12\nIntroduction to the empirical study.\nPage 1",
        "Journal of Academic Computing - Vol 12\nMethodology section detailing experimental apparatus.\nPage 2",
        "Journal of Academic Computing - Vol 12\nResults show significant improvement across trials.\n\nReferences\nSmith 2019 Paper.\n\nAppendix A\nRaw tables.\nPage 3",
    ]
    cleaned = clean_academic_text(
        pages,
        remove_repetitive_headers=True,
        remove_references=True,
        remove_appendices=True,
    )
    assert "Journal of Academic Computing" not in cleaned
    assert "References" not in cleaned
    assert "Appendix A" not in cleaned
    assert "Methodology section detailing experimental apparatus." in cleaned


def test_simhash_near_duplicate_similarity():
    t1 = "This thesis investigates distributed consensus algorithms across university institutional archival networks in East Africa."
    t2 = "This thesis investigates distributed consensus algorithms across university institutional archival networks in East Africa today."
    t3 = "Quantum chromodynamics lattice simulations at high baryon chemical potential exhibit phase transition phenomena."
    h1, h2, h3 = compute_simhash(t1), compute_simhash(t2), compute_simhash(t3)
    assert hamming_distance(h1, h2) < hamming_distance(h1, h3)


def test_leakage_free_splitting_author_institution_and_duplicates():
    records = [
        {"doc_id": 1, "submission_id": 10, "duplicate_cluster_id": "cl_A", "authors": ["Alice Smith"], "institution": "Uni A"},
        {"doc_id": 2, "submission_id": 11, "duplicate_cluster_id": "cl_A", "authors": ["Bob Jones"], "institution": "Uni B"},
        {"doc_id": 3, "submission_id": 12, "duplicate_cluster_id": "cl_B", "authors": ["Alice Smith"], "institution": "Uni A"},
        {"doc_id": 4, "submission_id": 13, "duplicate_cluster_id": "cl_C", "authors": ["Carol Lee"], "institution": "Uni C"},
        {"doc_id": 5, "submission_id": 14, "duplicate_cluster_id": "cl_D", "authors": ["Dan Kim"], "institution": "Uni D"},
        {"doc_id": 6, "submission_id": 15, "duplicate_cluster_id": "cl_E", "authors": ["Eve Wu"], "institution": "Uni E"},
    ]

    # Author grouping: doc 1 & doc 2 share duplicate cluster cl_A; doc 1 & doc 3 share author Alice Smith -> all 3 MUST be in same split!
    splits_author = assign_leakage_free_splits(records, group_by="author", train_ratio=0.5, val_ratio=0.25, test_ratio=0.25, seed=7)
    assert splits_author[1][0] == splits_author[2][0] == splits_author[3][0]

    # Deterministic given same seed
    splits_author_2 = assign_leakage_free_splits(records, group_by="author", train_ratio=0.5, val_ratio=0.25, test_ratio=0.25, seed=7)
    assert splits_author == splits_author_2

    # Institution grouping: every institution's documents appear in exactly one split
    splits_inst = assign_leakage_free_splits(records, group_by="institution", train_ratio=0.5, val_ratio=0.25, test_ratio=0.25, seed=99)
    assert splits_inst[1][0] == splits_inst[3][0]
