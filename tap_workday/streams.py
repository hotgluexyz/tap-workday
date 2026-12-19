"""Reference data for coding Corpay transactions in Workday Finance."""

from xml.etree import ElementTree as ET

from tap_workday.client import NS, WD, WorkdayStream, boolean, reference_ids, text


class CompaniesStream(WorkdayStream):
    name = "companies"
    operation = "Get_Workday_Companies"
    record_element = "Company"
    reference_type = "Company_Reference_ID"
    fields = {
        "name": "Company_Data/Organization_Data/Organization_Name",
        "code": "Company_Data/Organization_Data/Organization_Code",
        "active": "Company_Data/Organization_Data/Organization_Active",
    }
    boolean_fields = ("active",)
    schema = {
        **WorkdayStream.schema,
        "properties": {
            **WorkdayStream.schema["properties"],
            "code": {"type": ["string", "null"]},
            "active": {"type": ["boolean", "null"]},
        },
    }


class CostCentersStream(CompaniesStream):
    name = "cost_centers"
    operation = "Get_Cost_Centers"
    record_element = "Cost_Center"
    reference_type = "Cost_Center_Reference_ID"
    response_group = {"Include_Reference": "true", "Include_Cost_Center_Data": "true"}
    fields = {
        field: path.replace("Company_Data/", "Cost_Center_Data/")
        for field, path in CompaniesStream.fields.items()
    }


class SpendCategoriesStream(WorkdayStream):
    name = "spend_categories"
    operation = "Get_Resource_Categories"
    record_element = "Resource_Category"
    reference_type = "Spend_Category_ID"
    response_group = {"Include_Reference": "true"}
    fields = {
        "name": "Resource_Category_Data/Resource_Category_Name",
        "inactive": "Resource_Category_Data/Inactive",
        "expense_usage": "Resource_Category_Data/Expense_Usage",
        "procurement_usage": "Resource_Category_Data/Procurement_Usage",
    }
    boolean_fields = ("inactive", "expense_usage", "procurement_usage")
    schema = {
        **WorkdayStream.schema,
        "properties": {
            **WorkdayStream.schema["properties"],
            **{field: {"type": ["boolean", "null"]} for field in boolean_fields},
        },
    }


class SuppliersStream(WorkdayStream):
    name = "suppliers"
    service = "Resource_Management"
    operation = "Get_Suppliers"
    record_element = "Supplier"
    reference_type = "Supplier_Reference_ID"
    response_group = {"Include_Reference": "true"}
    fields = {
        "name": "Supplier_Data/Supplier_Name",
        "supplier_id": "Supplier_Data/Supplier_ID",
    }
    schema = {
        **WorkdayStream.schema,
        "properties": {
            **WorkdayStream.schema["properties"],
            "supplier_id": {"type": ["string", "null"]},
        },
    }


class LedgerAccountsStream(WorkdayStream):
    """Ledger accounts are nested in account sets, not a Get_Ledger_Accounts API."""

    name = "ledger_accounts"
    operation = "Get_Account_Sets"
    primary_keys = ["account_set_id", "account_number"]
    schema = {
        "type": "object",
        "required": ["account_set_id", "account_number"],
        "properties": {
            **{
                field: {"type": ["string", "null"]}
                for field in (
                    "account_set_name",
                    "name",
                    "account_type",
                    "raw_xml",
                )
            },
            "account_set_id": {"type": "string"},
            "account_number": {"type": "string"},
            "retired": {"type": ["boolean", "null"]},
        },
    }

    def parse_records(self, response):
        for account_set in response.findall("wd:Response_Data/wd:Account_Set", NS):
            ids = reference_ids(account_set, "Account_Set_Reference")
            data = account_set.find("wd:Account_Set_Data", NS)
            if data is None:
                raise ValueError("ledger_accounts: missing Account_Set_Data")
            set_id = ids.get("Account_Set_ID") or text(data, "Account_Set_ID")
            for account in data.findall("wd:Ledger_Account_Data", NS):
                number = text(account, "Ledger_Account_Identifier")
                if not set_id or not number:
                    raise ValueError("ledger_accounts: missing account set or account number")
                yield {
                    "account_set_id": set_id,
                    "account_set_name": text(data, "Account_Set_Name"),
                    "account_number": number,
                    "name": text(account, "Ledger_Account_Name"),
                    "account_type": reference_ids(account, "Ledger_Account_Type_Reference").get(
                        "Ledger_Account_Type_ID"
                    ),
                    "retired": boolean(text(account, "Retired")),
                    "raw_xml": ET.tostring(account, encoding="unicode"),
                }


def number(value):
    """Convert XML decimals without conflating zero and missing."""
    return None if value is None else float(value)


def add_company_and_dates(criteria, config, stream, after, before):
    """Limit a transaction request to the configured companies and date range."""
    missing = [key for key in ("company_ids", "start_date", "end_date") if not config.get(key)]
    if missing:
        raise ValueError(f"{stream}: config is missing {', '.join(missing)}")
    for company_id in config["company_ids"]:
        reference = ET.SubElement(criteria, f"{{{WD}}}Company_Reference")
        ET.SubElement(
            reference, f"{{{WD}}}ID", {f"{{{WD}}}type": "Company_Reference_ID"}
        ).text = company_id
    ET.SubElement(criteria, f"{{{WD}}}{after}").text = config["start_date"][:10]
    ET.SubElement(criteria, f"{{{WD}}}{before}").text = config["end_date"][:10]


class SupplierInvoicesStream(WorkdayStream):
    """One row per supplier invoice line."""

    name = "supplier_invoices"
    service = "Resource_Management"
    operation = "Get_Supplier_Invoices"
    response_group = {"Include_Reference": "true"}
    primary_keys = ["invoice_wid", "line_number"]
    schema = {
        "type": "object",
        "required": ["invoice_wid", "line_number"],
        "properties": {
            **{
                field: {"type": ["string", "null"]}
                for field in (
                    "supplier_invoice_id",
                    "company_id",
                    "company_wid",
                    "supplier_id",
                    "supplier_wid",
                    "contingent_worker_id",
                    "spend_category_id",
                    "raw_xml",
                )
            },
            "invoice_wid": {"type": "string"},
            "line_number": {"type": "integer"},
            "amount": {"type": ["number", "null"]},
        },
    }

    def add_request_criteria(self, request):
        criteria = ET.SubElement(request, f"{{{WD}}}Request_Criteria")
        add_company_and_dates(
            criteria,
            self.config,
            self.name,
            "Invoice_Date_On_or_After",
            "Invoice_Date_On_or_Before",
        )

    def parse_records(self, response):
        for invoice in response.findall("wd:Response_Data/wd:Supplier_Invoice", NS):
            wid = reference_ids(invoice, "Supplier_Invoice_Reference").get("WID")
            data = invoice.find("wd:Supplier_Invoice_Data", NS)
            if not wid or data is None:
                raise ValueError("supplier_invoices: missing invoice WID or Supplier_Invoice_Data")
            company = reference_ids(data, "Company_Reference")
            supplier = reference_ids(data, "Supplier_Reference")
            lines = data.findall("wd:Invoice_Line_Replacement_Data", NS)
            for index, line in enumerate(lines, 1):
                yield {
                    "invoice_wid": wid,
                    "line_number": index,
                    "supplier_invoice_id": text(data, "Supplier_Invoice_ID"),
                    "company_id": company.get("Company_Reference_ID"),
                    "company_wid": company.get("WID"),
                    "supplier_id": supplier.get("Supplier_ID"),
                    "supplier_wid": supplier.get("WID"),
                    "contingent_worker_id": reference_ids(data, "Contingent_Worker_Reference").get(
                        "Contingent_Worker_ID"
                    ),
                    "spend_category_id": reference_ids(line, "Spend_Category_Reference").get(
                        "Spend_Category_ID"
                    ),
                    "amount": number(text(line, "Extended_Amount")),
                    "raw_xml": ET.tostring(line, encoding="unicode"),
                }


class SupplierPaymentsStream(WorkdayStream):
    """One row per invoice a supplier or contingent-worker payment settled.

    Get_Payments also returns payroll and expense payments to employees; those are skipped.
    """

    name = "supplier_payments"
    service = "Settlement_Services"
    operation = "Get_Payments"
    response_group = {
        "Include_Reference": "true",
        "Include_Payment_Group_Data": "true",
        "Include_Originating_Bank_Data": "false",
        "Include_Payroll_Remittance_Data": "false",
    }
    primary_keys = ["payment_wid", "line_number"]
    schema = {
        "type": "object",
        "required": ["payment_wid", "line_number"],
        "properties": {
            **{
                field: {"type": ["string", "null"]}
                for field in (
                    "payment_date",
                    "payment_status",
                    "company_id",
                    "company_wid",
                    "supplier_id",
                    "supplier_wid",
                    "contingent_worker_id",
                    "document_id",
                    "raw_xml",
                )
            },
            "payment_wid": {"type": "string"},
            "line_number": {"type": "integer"},
            "amount_paid": {"type": ["number", "null"]},
        },
    }

    def add_request_criteria(self, request):
        criteria = ET.SubElement(request, f"{{{WD}}}Request_Criteria")
        add_company_and_dates(
            ET.SubElement(criteria, f"{{{WD}}}General_Payment_Criteria"),
            self.config,
            self.name,
            "Payment_Date_on_Date_Or_After",
            "Payment_Date_on_Date_Or_Before",
        )

    def parse_records(self, response):
        for payment in response.findall("wd:Response_Data/wd:Payment", NS):
            wid = reference_ids(payment, "Payment_Reference").get("WID")
            data = payment.find("wd:Payment_Data", NS)
            if not wid or data is None:
                raise ValueError("supplier_payments: missing payment WID or Payment_Data")
            payee = reference_ids(data, "Receiving_Party_Reference")
            if not (payee.get("Supplier_ID") or payee.get("Contingent_Worker_ID")):
                continue
            company = reference_ids(data, "Company_Reference")
            documents = data.findall("wd:Remittance_Data/wd:Document_Remittance_Data", NS)
            for index, document in enumerate(documents, 1):
                yield {
                    "payment_wid": wid,
                    "line_number": index,
                    "payment_date": text(data, "Payment_Group_Data/Payment_Date"),
                    "payment_status": text(data, "Payment_Status"),
                    "company_id": company.get("Company_Reference_ID"),
                    "company_wid": company.get("WID"),
                    "supplier_id": payee.get("Supplier_ID"),
                    "supplier_wid": payee.get("WID") if payee.get("Supplier_ID") else None,
                    "contingent_worker_id": payee.get("Contingent_Worker_ID"),
                    "document_id": text(document, "Document_ID"),
                    "amount_paid": number(text(document, "Amount_Paid")),
                    "raw_xml": ET.tostring(document, encoding="unicode"),
                }
