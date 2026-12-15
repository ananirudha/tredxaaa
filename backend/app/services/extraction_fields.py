"""The fields Tradexa asks the AI to read from each document type.

Keys are stable identifiers used later by cross-document verification (Phase 6).
"""

FIELD_LABELS: dict[str, str] = {
    "document_number": "Document number",
    "document_date": "Document date",
    "seller": "Seller / exporter",
    "buyer": "Buyer / importer",
    "consignee": "Consignee",
    "notify_party": "Notify party",
    "shipper": "Shipper",
    "applicant": "Applicant",
    "beneficiary": "Beneficiary",
    "issuing_bank": "Issuing bank",
    "advising_bank": "Advising bank",
    "issuer": "Issued by",
    "goods_description": "Description of goods",
    "hs_codes": "HS codes",
    "country_of_origin": "Country of origin",
    "currency": "Currency",
    "total_amount": "Total amount",
    "unit_price": "Unit price",
    "total_quantity": "Total quantity",
    "quantity_unit": "Quantity unit",
    "net_weight": "Net weight",
    "gross_weight": "Gross weight",
    "package_count": "Number of packages",
    "incoterms": "Incoterms",
    "payment_terms": "Payment terms",
    "port_of_loading": "Port of loading",
    "port_of_discharge": "Port of discharge",
    "vessel": "Vessel",
    "voyage": "Voyage number",
    "container_numbers": "Container numbers",
    "shipment_date": "Shipment / on-board date",
    "lc_number": "LC number",
    "lc_expiry_date": "LC expiry date",
    "latest_shipment_date": "Latest shipment date",
    "proforma_invoice_number": "Proforma invoice number",
    "insured_amount": "Insured amount",
    "policy_number": "Policy or cover note number",
    "permit_number": "Permit number",
    "validity_date": "Valid until",
    "bin_number": "BIN",
    "test_result": "Test result",
}

_COMMON = ["document_number", "document_date"]

FIELDS_BY_TYPE: dict[str, list[str]] = {
    "COMMERCIAL_INVOICE": _COMMON
    + [
        "seller",
        "buyer",
        "consignee",
        "goods_description",
        "hs_codes",
        "country_of_origin",
        "currency",
        "unit_price",
        "total_amount",
        "total_quantity",
        "quantity_unit",
        "incoterms",
        "payment_terms",
        "port_of_loading",
        "port_of_discharge",
        "lc_number",
        "proforma_invoice_number",
    ],
    "PACKING_LIST": _COMMON
    + [
        "seller",
        "buyer",
        "goods_description",
        "total_quantity",
        "quantity_unit",
        "net_weight",
        "gross_weight",
        "package_count",
        "container_numbers",
        "lc_number",
    ],
    "BILL_OF_LADING": _COMMON
    + [
        "shipper",
        "consignee",
        "notify_party",
        "goods_description",
        "vessel",
        "voyage",
        "port_of_loading",
        "port_of_discharge",
        "container_numbers",
        "gross_weight",
        "package_count",
        "shipment_date",
        "lc_number",
    ],
    "LETTER_OF_CREDIT": _COMMON
    + [
        "applicant",
        "beneficiary",
        "issuing_bank",
        "advising_bank",
        "currency",
        "total_amount",
        "goods_description",
        "incoterms",
        "port_of_loading",
        "port_of_discharge",
        "lc_expiry_date",
        "latest_shipment_date",
        "lc_number",
    ],
    "LCA_FORM": _COMMON
    + [
        "applicant",
        "beneficiary",
        "issuing_bank",
        "currency",
        "total_amount",
        "goods_description",
        "hs_codes",
    ],
    "INSURANCE_COVER_NOTE": _COMMON
    + ["policy_number", "issuer", "buyer", "goods_description", "insured_amount", "currency", "vessel"],
    "IMPORT_PERMIT": _COMMON
    + ["permit_number", "issuer", "buyer", "goods_description", "hs_codes", "validity_date"],
    "PROFORMA_INVOICE": _COMMON
    + [
        "seller",
        "buyer",
        "goods_description",
        "hs_codes",
        "currency",
        "unit_price",
        "total_amount",
        "total_quantity",
        "quantity_unit",
        "incoterms",
        "payment_terms",
    ],
    "PURCHASE_ORDER": _COMMON
    + ["seller", "buyer", "goods_description", "currency", "total_amount", "total_quantity", "quantity_unit"],
    "BIN_CERTIFICATE": _COMMON + ["bin_number", "buyer", "issuer"],
    "CERTIFICATE_OF_ORIGIN": _COMMON
    + [
        "seller",
        "consignee",
        "goods_description",
        "hs_codes",
        "country_of_origin",
        "issuer",
        "total_quantity",
    ],
    "PHYTOSANITARY_CERTIFICATE": _COMMON
    + ["seller", "consignee", "goods_description", "country_of_origin", "issuer", "total_quantity"],
    "PRODUCT_TEST_REPORT": _COMMON + ["issuer", "goods_description", "test_result"],
}

ALL_FIELDS: list[str] = list(FIELD_LABELS)


def fields_for(type_code: str | None) -> list[str]:
    """Fields for a type; every field when the type is not known yet (unclassified uploads)."""
    return FIELDS_BY_TYPE.get(type_code or "", ALL_FIELDS)
