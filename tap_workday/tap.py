"""Singer tap for Workday Finance SOAP reference data."""

from hotglue_singer_sdk import Tap

from tap_workday.auth import WorkdayOAuthAuthenticator, oauth_token_url
from tap_workday.streams import (
    CompaniesStream,
    CostCentersStream,
    LedgerAccountsStream,
    SpendCategoriesStream,
    SupplierInvoicesStream,
    SupplierPaymentsStream,
    SuppliersStream,
)


class TapWorkday(Tap):
    name = "tap-workday"
    config_jsonschema = {
        "type": "object",
        "required": ["host", "tenant"],
        "anyOf": [
            {"required": ["username", "password"]},
            {"required": ["client_id", "client_secret", "refresh_token"]},
        ],
        "properties": {
            "host": {
                "type": "string",
                "description": "HTTPS SOAP/services host origin, without /ccx/service",
            },
            "auth_host": {
                "type": ["string", "null"],
                "description": "HTTPS Workday UI origin used during OAuth authorization",
            },
            "tenant": {"type": "string", "minLength": 1},
            "username": {
                "type": "string",
                "minLength": 1,
                "description": "ISU username including @tenant",
            },
            "password": {
                "type": "string",
                "minLength": 1,
                "secret": True,
                "writeOnly": True,
            },
            "client_id": {"type": "string", "minLength": 1},
            "client_secret": {
                "type": "string",
                "minLength": 1,
                "secret": True,
                "writeOnly": True,
            },
            "refresh_token": {
                "type": "string",
                "minLength": 1,
                "secret": True,
                "writeOnly": True,
            },
            "access_token": {
                "type": ["string", "null"],
                "secret": True,
                "writeOnly": True,
            },
            "expires_in": {"type": ["integer", "null"]},
            "api_version": {
                "type": "string",
                "pattern": "^v[0-9]+\\.[0-9]+$",
                "default": "v48.0",
            },
            "page_size": {
                "type": "integer",
                "minimum": 1,
                "maximum": 999,
                "default": 100,
            },
            "request_timeout": {"type": "integer", "minimum": 1, "default": 120},
            "company_ids": {
                "type": "array",
                "items": {"type": "string", "minLength": 1},
                "description": "Company_Reference_IDs that supplier_invoices and supplier_payments are limited to",
            },
            "start_date": {
                "type": "string",
                "description": "First invoice/payment date for supplier_invoices and supplier_payments",
            },
            "end_date": {
                "type": "string",
                "description": "Last invoice/payment date for supplier_invoices and supplier_payments",
            },
        },
    }

    @classmethod
    def access_token_support(cls, connector=None):
        if connector is None:
            return WorkdayOAuthAuthenticator, None
        return (
            WorkdayOAuthAuthenticator,
            oauth_token_url(connector.config["host"], connector.config["tenant"]),
        )

    def discover_streams(self):
        return [
            stream(tap=self)
            for stream in (
                CompaniesStream,
                CostCentersStream,
                SpendCategoriesStream,
                LedgerAccountsStream,
                SuppliersStream,
                SupplierInvoicesStream,
                SupplierPaymentsStream,
            )
        ]


if __name__ == "__main__":
    TapWorkday.cli()
