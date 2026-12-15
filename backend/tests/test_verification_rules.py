from datetime import date

from app.services.verification_rules import (
    MISMATCH,
    NEEDS_REVIEW,
    PASS,
    DocInput,
    FieldValue,
    cmp_amount_covers,
    cmp_amount_within,
    cmp_containers,
    cmp_count,
    cmp_date_not_after,
    cmp_hs,
    cmp_name,
    cmp_port,
    cmp_quantity,
    cmp_ref,
    norm_name,
    parse_date,
    parse_quantity,
    run_checks,
)


def sev(result):
    return result[0] if result else None


def test_quantities_and_units():
    assert parse_quantity("100,000 KGS") == (100000.0, "KG")
    assert parse_quantity("98.5 MT") == (98500.0, "KG")
    assert parse_quantity("100000", "kg") == (100000.0, "KG")
    assert parse_quantity("1,200 cartons") == (1200.0, "CARTON")
    assert parse_quantity("no number") is None
    assert sev(cmp_quantity("100 MT", "100,000 kg", {})) == PASS
    assert sev(cmp_quantity("100,300 kg", "100,000 kg", {})) == PASS  # within 0.5%
    assert cmp_quantity("98,500 kg", "100,000 kg", {}) == (MISMATCH, "The quantities differ by 1,500 kg.")
    assert sev(cmp_quantity("1,200 cartons", "24,000 kg", {})) == NEEDS_REVIEW
    assert cmp_quantity("n/a", "100 kg", {}) is None


def test_names():
    assert norm_name("M/S Dhaka Textiles Ltd., 12 Motijheel C/A") == "DHAKA TEXTILES"
    assert sev(cmp_name("Dhaka Textiles Limited", "DHAKA TEXTILES LTD.", {})) == PASS
    assert sev(cmp_name("Ningbo Cotton Co", "Ningbo Cotton Trading Co", {})) == PASS
    assert sev(cmp_name("Ningbo Cotton", "Ningbo Coton", {})) == NEEDS_REVIEW
    assert sev(cmp_name("Ningbo Cotton", "Shanghai Yarn", {})) == MISMATCH
    assert sev(cmp_name("Ningbo Cotton", "Shanghai Yarn", {"fail": NEEDS_REVIEW})) == NEEDS_REVIEW


def test_ports_dates_refs_and_more():
    assert sev(cmp_port("Chittagong, Bangladesh", "Chattogram Port", {})) == PASS
    assert sev(cmp_port("Ningbo", "Shanghai", {})) == NEEDS_REVIEW
    for text in ("15/03/2026", "15 MAR 2026", "Mar 15, 2026", "2026-03-15", "15-Mar-26"):
        assert parse_date(text) == date(2026, 3, 15), text
    assert parse_date("sometime soon") is None
    assert sev(cmp_date_not_after("10 MAR 2026", "2026-03-15", {})) == PASS
    assert cmp_date_not_after("20 MAR 2026", "2026-03-15", {}) == (
        MISMATCH,
        "The date is 5 day(s) after the deadline.",
    )
    assert sev(cmp_ref("LC-0098/734", "lc 0098734", {})) == PASS
    assert sev(cmp_ref("LC-1", "LC-2", {})) == MISMATCH
    assert sev(cmp_count("400 bales", "400", {})) == PASS
    assert sev(cmp_containers("MSCU1234567, TGHU7654321", "TGHU 7654321 MSCU1234567", {})) == PASS
    assert sev(cmp_containers("MSCU1234567", "MSCU7654321", {})) == MISMATCH
    assert sev(cmp_amount_within("USD 98,500.00", "USD 100,000", {})) == PASS
    assert sev(cmp_amount_within("USD 100,500", "USD 100,000", {})) == MISMATCH
    assert sev(cmp_amount_covers("100,000", "110,000", {})) == PASS
    assert sev(cmp_amount_covers("100,000", "90,000", {})) == NEEDS_REVIEW
    assert sev(cmp_hs("5201.00; 5203.00", "5201.00", {})) == PASS
    assert sev(cmp_hs("5205.11", "5201.00", {})) == NEEDS_REVIEW


def _doc(doc_id, type_code, **fields):
    return DocInput(
        doc_id, f"v-{doc_id}", type_code, type_code.title(), {k: FieldValue(v, 1) for k, v in fields.items()}
    )


def test_run_checks_pairs_documents_and_skips_missing_values():
    ci = _doc("ci", "COMMERCIAL_INVOICE", total_quantity="100,000", quantity_unit="kg", lc_number="LC1")
    pl = _doc("pl", "PACKING_LIST", total_quantity="100 MT")
    lc = _doc("lc", "LETTER_OF_CREDIT", lc_number="LC2")
    findings = run_checks([ci, pl, lc], {"hs_code": None, "port_of_discharge": None})
    by_code = {f.check_code: f for f in findings}
    assert by_code["ci_pl_quantity"].severity == PASS  # unit taken from the invoice's unit field
    assert by_code["ci_lc_number"].severity == MISMATCH
    assert by_code["ci_lc_number"].document_ids == ["ci", "lc"]
    assert "ci_pl_lc" not in by_code  # packing list has no LC number: skipped, not passed
    again = {f.check_code: f for f in run_checks([ci, pl, lc], {})}
    assert again["ci_lc_number"].fingerprint() == by_code["ci_lc_number"].fingerprint()
