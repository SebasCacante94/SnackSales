"""Tests for the ``sales:export`` endpoint (ADR 0011).

The endpoint is where the feature stops being a serializer and becomes a
promise: *the file is what the Administrator is looking at*. Most tests here
are that promise from different angles, plus the one boundary that matters most
- ``sales.export`` must be a real permission, not an alias for ``sales.view_own``.

Two behaviors are asserted here that are easy to lose in a refactor and that
the ticket is explicit about:

- **The date range is mandatory.** A missing ``date_from``/``date_to`` is a
  400, never a file containing the entire history. Requiring the range is the
  control that stops "export everything" from happening by accident.
- **Exporting writes nothing.** No row changes, no ``AuditLog``. Reading is not
  an auditable event.
"""

from __future__ import annotations

import csv
import io
from datetime import date, datetime, timedelta
from typing import cast

import pytest
from django.contrib.auth.models import Group, Permission
from django.http import FileResponse
from django.test import Client
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.accounts.models import User, UserPermissionOverride
from apps.accounts.permissions import (
    ADMINISTRATOR_GROUP_NAME,
    DEFAULT_GROUP_NAME,
    has_permission,
)
from apps.accounts.tests.factories import (
    AdminFactory,
    AdministratorFactory,
    VendorFactory,
)
from apps.audit.models import AuditLog
from apps.customers.models import Client as ClientModel
from apps.customers.tests.factories import ClientFactory
from apps.sales.exporting import EXPORT_COLUMNS
from apps.sales.forms import FUTURE_DATE_ERROR, SalesFilterForm
from apps.sales.models import Sale
from apps.sales.tests.factories import SaleFactory, SaleItemFactory
from apps.sales.views import _apply_filters

pytestmark = pytest.mark.django_db

#: A range wide enough that no test has to name a date unless it means to.
#: The upper bound cannot be a far-future date any more - "no date after today"
#: is a rule both sales filters now share, so 2100 would be refused before any
#: assertion ran. Today is the widest legal bound there is, and it still covers
#: every sale these tests create (all of them are in the past), so the suite
#: keeps its whole-history default and picks up the new rule with everyone else.
WIDE_FROM = date(2000, 1, 1)
WIDE_TO = timezone.localdate()

EXPORT_URL = reverse("sales:export")


def _sale_on(
    day: date,
    *,
    client: ClientModel | None = None,
    vendor: User | None = None,
    status: str = Sale.Status.ACTIVE,
    lines: int = 1,
) -> Sale:
    """Return a Sale created at noon Bogotá time on ``day``, with ``lines`` lines.

    ``created_at`` is written explicitly because the date filters are the seam
    under test: a factory stamping "now" would turn every date assertion into a
    test of the clock.
    """
    sale = cast(
        Sale,
        SaleFactory(
            client=client or ClientFactory(),
            vendor=vendor or VendorFactory(),
            status=status,
        ),
    )
    total = 0
    for _ in range(lines):
        item = SaleItemFactory(sale=sale, quantity=1, unit_price=1000)
        total += item.subtotal
    sale.total = total
    sale.created_at = timezone.make_aware(
        datetime(day.year, day.month, day.day, 12, 0), timezone.get_current_timezone()
    )
    sale.save(update_fields=["total", "created_at"])
    return sale


def _sale_at(sale: Sale, moment: datetime) -> Sale:
    """Move ``sale`` to ``moment`` (naive Bogotá wall clock) and return it."""
    Sale.objects.filter(pk=sale.pk).update(
        created_at=timezone.make_aware(moment, timezone.get_current_timezone())
    )
    return sale


def _administrator() -> User:
    """Return a non-superuser Administrator, the holder of ``sales.export``."""
    return cast(User, AdministratorFactory())


def _group_member(group_name: str) -> User:
    """Return a non-superuser User who belongs to ``group_name`` only."""
    user = cast(User, AdminFactory(is_superuser=False))
    user.groups.add(Group.objects.get(name=group_name))
    return user


def _post(http: Client, **data: object):
    """POST to ``sales:export`` with the given form fields."""
    return http.post(EXPORT_URL, data={key: str(value) for key, value in data.items()})


def _valid(**overrides: object) -> dict[str, object]:
    """Return a valid export submission, wide range, CSV."""
    payload: dict[str, object] = {
        "date_from": WIDE_FROM,
        "date_to": WIDE_TO,
        "format": "csv",
    }
    payload.update(overrides)
    return payload


def _export(http: Client, **overrides: object) -> FileResponse:
    """POST a valid export and assert it produced a file."""
    response = _post(http, **_valid(**overrides))
    assert response.status_code == 200, response.status_code
    assert isinstance(response, FileResponse)
    return response


def _body(response: FileResponse) -> bytes:
    """Return the full response body.

    ``response.close()`` is deliberately not called: it sends
    ``request_finished`` a second time, which fires ``close_old_connections``
    and closes the connection inside the test's atomic block - so the very next
    query in the test would fail with "the connection is closed". The stream is
    a ``BytesIO`` over bytes this process just built, so there is nothing to
    release that the garbage collector will not.
    """
    return b"".join(response.streaming_content)


def _csv_rows(response: FileResponse) -> list[list[str]]:
    """Return the CSV rows, header included, as the reader sees them."""
    return list(csv.reader(io.StringIO(_body(response).decode("utf-8-sig"))))


def _xlsx_rows(response: FileResponse) -> list[list[object]]:
    """Return the workbook rows, header included, as the reader sees them."""
    workbook = load_workbook(io.BytesIO(_body(response)))
    sheet = workbook[workbook.sheetnames[0]]
    return [[cell.value for cell in row] for row in sheet.iter_rows()]


def _login(user: User) -> Client:
    """Return an HTTP client logged in as ``user``."""
    http = Client()
    http.force_login(user)
    return http


class TestExportPermission:
    """``sales.export`` is a real boundary, enforced at the view."""

    def test_anonymous_should_be_redirected_to_login(self) -> None:
        """Not a 403: an anonymous request never reaches the permission check."""
        response = _post(Client(), **_valid())
        assert response.status_code == 302
        assert "login" in response["Location"]

    def test_sales_view_without_sales_export_should_get_403(self) -> None:
        """The aliasing case: ``sales.view_own`` must NOT be enough.

        This is the test that makes the ticket 02 permission real. A Vendor
        holds ``sales.view_own`` from the base group, so an endpoint gated on
        it would let every Vendor extract the whole business's sales history.
        """
        vendor = VendorFactory()
        assert has_permission(vendor, "sales.view_own")
        assert not has_permission(vendor, "sales.export")

        response = _post(_login(vendor), **_valid())

        assert response.status_code == 403

    def test_base_group_vendor_should_get_403(self) -> None:
        """The stock ``Usuario general`` group carries no export capability."""
        vendor = _group_member(DEFAULT_GROUP_NAME)
        assert has_permission(vendor, "sales.view_own")
        assert not has_permission(vendor, "sales.export")

        assert _post(_login(vendor), **_valid()).status_code == 403

    def test_administrator_group_member_should_be_allowed(self) -> None:
        """The non-superuser Administrator path is the real one in production."""
        admin = _group_member(ADMINISTRATOR_GROUP_NAME)
        assert not admin.is_superuser
        assert has_permission(admin, "sales.export")

        assert _post(_login(admin), **_valid()).status_code == 200

    def test_user_without_any_permission_should_get_403(self) -> None:
        from apps.accounts.tests.factories import UserFactory

        response = _post(_login(UserFactory()), **_valid())
        assert response.status_code == 403

    def test_revoked_export_permission_should_get_403(self) -> None:
        """An explicit revoke wins over the Administrator group's grant (BR-010).

        The permission-management services only manage ``Usuario general``
        targets, so the revoke override an Administrator would receive is
        recorded directly here - the point under test is that ``has_permission``
        honours it, not how the row was written.
        """
        admin = _group_member(ADMINISTRATOR_GROUP_NAME)
        http = _login(admin)
        assert _post(http, **_valid()).status_code == 200

        UserPermissionOverride.objects.create(
            user=admin,
            permission=Permission.objects.get(codename="sales.export"),
        )

        assert _post(http, **_valid()).status_code == 403

    def test_a_get_should_not_be_allowed(self) -> None:
        """POST only: a GET link would export the history on a prefetch."""
        response = _login(_administrator()).get(EXPORT_URL)
        assert response.status_code == 405


class TestExportRequiresADateRange:
    """The range is mandatory: no range, no file."""

    def test_missing_both_dates_should_return_400(self) -> None:
        """Never a file with the whole history."""
        response = _post(_login(_administrator()), format="csv")
        assert response.status_code == 400

    def test_missing_date_from_should_return_400(self) -> None:
        """A half-open range is not a range."""
        response = _post(_login(_administrator()), date_to=WIDE_TO, format="csv")
        assert response.status_code == 400

    def test_missing_date_to_should_return_400(self) -> None:
        response = _post(_login(_administrator()), date_from=WIDE_FROM, format="csv")
        assert response.status_code == 400

    def test_the_whole_history_should_not_be_exported_without_a_range(self) -> None:
        """The exact accident the requirement exists to prevent."""
        _sale_on(date(2020, 5, 4))
        _sale_on(date(2021, 6, 5))

        response = _post(_login(_administrator()), format="csv")

        assert response.status_code == 400
        assert "ventas_" not in response.get("Content-Disposition", "")

    def test_unparsable_date_should_return_400(self) -> None:
        """A shape error is reported, not swallowed into an empty file."""
        response = _post(
            _login(_administrator()), date_from="ayer", date_to=WIDE_TO, format="csv"
        )
        assert response.status_code == 400

    def test_inverted_range_should_return_400(self) -> None:
        """``desde`` after ``hasta`` is a mistake, not an empty period."""
        response = _post(
            _login(_administrator()),
            date_from=date(2026, 3, 31),
            date_to=date(2026, 3, 1),
            format="csv",
        )
        assert response.status_code == 400

    @pytest.mark.parametrize("bound", ["date_from", "date_to"])
    def test_a_date_after_today_should_return_400(self, bound: str) -> None:
        """The rule the picker enforces is the endpoint's too.

        Both surfaces share ``SalesFilterForm.clean``, so a hand-made POST that
        skips the ``max`` bound meets the same refusal the list would have
        prevented before sending - and the complaint names the field.
        """
        tomorrow = timezone.localdate() + timedelta(days=1)
        payload: dict[str, object] = {
            "date_from": WIDE_FROM,
            "date_to": WIDE_TO,
            "format": "csv",
            bound: tomorrow,
        }
        response = _post(_login(_administrator()), **payload)

        assert response.status_code == 400
        assert FUTURE_DATE_ERROR in response.content.decode()

    def test_todays_date_should_still_be_exportable(self) -> None:
        """The bound is inclusive: a range ending today is the normal request."""
        today = timezone.localdate()
        _sale_on(today)
        _export(_login(_administrator()), date_from=today, date_to=today)

    def test_same_day_range_should_be_accepted(self) -> None:
        """A one-day range is the most common request, not an error."""
        day = date(2026, 3, 15)
        _sale_on(day)
        response = _post(
            _login(_administrator()), date_from=day, date_to=day, format="csv"
        )
        assert response.status_code == 200
        assert len(_csv_rows(response)) == 2

    def test_an_invalid_additional_filter_should_return_400(self) -> None:
        """A bad filter is reported, not silently dropped from the scope."""
        response = _post(_login(_administrator()), **_valid(status="inventado"))
        assert response.status_code == 400

    def test_an_unknown_format_should_return_400(self) -> None:
        """The format is a closed vocabulary, not a free extension."""
        response = _post(_login(_administrator()), **_valid(format="pdf"))
        assert response.status_code == 400


class TestExportResponse:
    """Headers, filename and encoding of the download."""

    def test_csv_content_type_should_be_text_csv(self) -> None:
        response = _export(_login(_administrator()), format="csv")
        assert response["Content-Type"].startswith("text/csv")

    def test_xlsx_content_type_should_be_the_office_spreadsheet_mime(self) -> None:
        """The real XLSX MIME, not ``application/octet-stream``."""
        response = _export(_login(_administrator()), format="xlsx")
        assert response["Content-Type"] == (
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )

    def test_content_disposition_should_be_an_attachment(self) -> None:
        """A download, never something the browser renders in place."""
        response = _export(_login(_administrator()))
        assert response["Content-Disposition"].startswith("attachment")

    def test_csv_filename_should_follow_the_documented_pattern(self) -> None:
        response = _export(
            _login(_administrator()),
            date_from=date(2026, 1, 1),
            date_to=date(2026, 1, 31),
        )
        assert "ventas_2026-01-01_2026-01-31.csv" in response["Content-Disposition"]

    def test_xlsx_filename_should_follow_the_documented_pattern(self) -> None:
        response = _export(
            _login(_administrator()),
            date_from=date(2026, 1, 1),
            date_to=date(2026, 1, 31),
            format="xlsx",
        )
        assert "ventas_2026-01-01_2026-01-31.xlsx" in response["Content-Disposition"]

    def test_csv_should_decode_as_utf8_with_bom(self) -> None:
        """The BOM survives the round trip: that is why it is in the serializer."""
        _sale_on(date(2026, 2, 2), client=ClientFactory(business_name="Tienda Aroma"))

        payload = _body(_export(_login(_administrator())))

        assert payload.startswith(b"\xef\xbb\xbf")
        assert "Tienda Aroma" in payload.decode("utf-8-sig")


class TestExportScope:
    """The file is exactly the filtered queryset."""

    def test_only_sales_inside_the_range_should_be_exported(self) -> None:
        _sale_on(date(2026, 2, 10))
        _sale_on(date(2026, 4, 10))

        rows = _csv_rows(
            _export(
                _login(_administrator()),
                date_from=date(2026, 2, 1),
                date_to=date(2026, 2, 28),
            )
        )

        assert len(rows) == 2
        assert rows[1][0] == "2026-02-10"

    def test_client_filter_should_scope_the_file(self) -> None:
        wanted = ClientFactory()
        _sale_on(date(2026, 2, 10), client=wanted)
        _sale_on(date(2026, 2, 10), client=ClientFactory())

        rows = _csv_rows(_export(_login(_administrator()), client=wanted.pk))

        assert len(rows) == 2
        assert rows[1][3] == wanted.business_name

    def test_vendor_filter_should_scope_the_file(self) -> None:
        wanted = VendorFactory()
        _sale_on(date(2026, 2, 10), vendor=wanted)
        _sale_on(date(2026, 2, 10), vendor=VendorFactory())

        rows = _csv_rows(_export(_login(_administrator()), vendor=wanted.pk))

        assert len(rows) == 2
        assert rows[1][4] == f"{wanted.first_name} {wanted.last_name}"

    def test_status_filter_should_scope_the_file(self) -> None:
        _sale_on(date(2026, 2, 10))
        _sale_on(date(2026, 2, 11), status=Sale.Status.CANCELLED)

        rows = _csv_rows(
            _export(_login(_administrator()), status=Sale.Status.CANCELLED)
        )

        assert len(rows) == 2
        assert rows[1][5] == Sale.Status.CANCELLED.label

    def test_combined_filters_should_apply_together(self) -> None:
        """Every dimension narrows the file at once, as on the list screen."""
        wanted_client = ClientFactory()
        wanted_vendor = VendorFactory()
        _sale_on(date(2026, 2, 10), client=wanted_client, vendor=wanted_vendor)
        _sale_on(date(2026, 2, 10), client=wanted_client, vendor=VendorFactory())
        _sale_on(date(2026, 2, 10), client=ClientFactory(), vendor=wanted_vendor)
        _sale_on(date(2026, 5, 10), client=wanted_client, vendor=wanted_vendor)

        rows = _csv_rows(
            _export(
                _login(_administrator()),
                date_from=date(2026, 2, 1),
                date_to=date(2026, 2, 28),
                client=wanted_client.pk,
                vendor=wanted_vendor.pk,
                status=Sale.Status.ACTIVE,
            )
        )

        assert len(rows) == 2

    def test_a_filter_with_no_matches_should_produce_a_header_only_csv(self) -> None:
        """ "Zero sales in this period" is an answer, not an error."""
        _sale_on(date(2026, 2, 10))

        rows = _csv_rows(
            _export(
                _login(_administrator()),
                # An empty period, not a future one: 2027 would now be rejected
                # by the shared "nothing after today" rule before it could show
                # that a period with no sales is a header-only file.
                date_from=date(1999, 1, 1),
                date_to=date(1999, 1, 31),
            )
        )

        assert rows == [list(EXPORT_COLUMNS)]

    def test_a_filter_with_no_matches_should_produce_a_valid_empty_xlsx(self) -> None:
        """Same rule for the workbook: header only, still openable."""
        rows = _xlsx_rows(
            _export(
                _login(_administrator()),
                date_from=date(1999, 1, 1),
                date_to=date(1999, 1, 31),
                format="xlsx",
            )
        )
        assert rows == [list(EXPORT_COLUMNS)]

    def test_one_row_should_be_produced_per_sale_line(self) -> None:
        """The row-per-line shape, end to end through the endpoint."""
        _sale_on(date(2026, 2, 10), lines=3)
        rows = _csv_rows(_export(_login(_administrator())))
        assert len(rows) == 1 + 3

    def test_the_export_should_not_be_paginated(self) -> None:
        """Every matching sale is exported, not the visible page."""
        for day in range(1, 12):
            _sale_on(date(2026, 2, day))

        rows = _csv_rows(
            _export(
                _login(_administrator()),
                date_from=date(2026, 2, 1),
                date_to=date(2026, 2, 28),
            )
        )

        assert len(rows) == 1 + 11

    def test_the_file_should_match_the_list_queryset_row_by_row(self) -> None:
        """The core promise: the file is what the list screen shows.

        The list view's own queryset is rebuilt here from the same
        ``SalesFilterForm`` and the same ``_apply_filters``, then compared
        against the downloaded file. This is the test that fails first if
        somebody gives the endpoint a private filter clause.
        """
        _sale_on(date(2026, 2, 10))
        _sale_on(date(2026, 2, 11), status=Sale.Status.CANCELLED)
        _sale_on(date(2026, 6, 1))

        fields = {
            "date_from": date(2026, 2, 1),
            "date_to": date(2026, 2, 28),
            "status": Sale.Status.ACTIVE,
        }
        form = SalesFilterForm(fields)
        assert form.is_valid(), form.errors
        expected = _apply_filters(Sale.objects.all(), form)
        expected_dates = {
            timezone.localtime(sale.created_at).date().isoformat()
            for sale in expected
            for _ in sale.items.all()
        }

        rows = _csv_rows(_export(_login(_administrator()), **fields))

        assert {row[0] for row in rows[1:]} == expected_dates
        assert expected_dates == {"2026-02-10"}


class TestExportDateBoundaries:
    """``America/Bogota`` boundaries, inclusive/exclusive as on the list."""

    def test_the_last_second_of_the_day_should_be_inside_the_range(self) -> None:
        _sale_at(_sale_on(date(2026, 2, 10)), datetime(2026, 2, 10, 23, 59, 59))

        rows = _csv_rows(
            _export(
                _login(_administrator()),
                date_from=date(2026, 2, 10),
                date_to=date(2026, 2, 10),
            )
        )

        assert len(rows) == 2

    def test_the_first_second_of_the_next_day_should_be_outside_the_range(self) -> None:
        """The upper bound is exclusive, so a day does not leak into its neighbor."""
        _sale_at(_sale_on(date(2026, 2, 10)), datetime(2026, 2, 11, 0, 0, 0))

        rows = _csv_rows(
            _export(
                _login(_administrator()),
                date_from=date(2026, 2, 10),
                date_to=date(2026, 2, 10),
            )
        )

        assert rows == [list(EXPORT_COLUMNS)]

    def test_a_late_sale_should_keep_its_own_date_in_the_file(self) -> None:
        """The exported date is the Bogotá day, not the UTC day."""
        _sale_at(_sale_on(date(2026, 2, 10)), datetime(2026, 2, 10, 23, 30))

        rows = _csv_rows(
            _export(
                _login(_administrator()),
                date_from=date(2026, 2, 10),
                date_to=date(2026, 2, 10),
            )
        )

        assert rows[1][0] == "2026-02-10"
        assert rows[1][1] == "23:30"


class TestExportWritesNothing:
    """Reading is not an auditable event."""

    def test_the_export_should_not_create_audit_rows(self) -> None:
        _sale_on(date(2026, 2, 10))
        before = AuditLog.objects.count()

        _body(_export(_login(_administrator())))

        assert AuditLog.objects.count() == before

    def test_the_export_should_not_change_any_sale(self) -> None:
        _sale_on(date(2026, 2, 10), lines=2)
        snapshot = list(
            Sale.objects.order_by("pk").values("status", "total", "version")
        )

        _body(_export(_login(_administrator())))

        assert (
            list(Sale.objects.order_by("pk").values("status", "total", "version"))
            == snapshot
        )

    def test_the_export_should_not_create_rows(self) -> None:
        _sale_on(date(2026, 2, 10))
        before = Sale.objects.count()

        _body(_export(_login(_administrator())))

        assert Sale.objects.count() == before
