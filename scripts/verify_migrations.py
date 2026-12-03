"""Compare legacy fixture data before and after the GymFlow schema upgrade."""

import argparse
import json
from pathlib import Path
import re
import subprocess


PROJECTIONS = {
    "gym_membership": {
        "users": "id,email,display_name,role,is_active,avatar_object_key,created_at",
        "membership_plans": "id,name,amount_vnd,duration_days,is_active",
        "subscriptions": "id,member_id,plan_id,plan_name_snapshot,amount_vnd,duration_days,currency,"
        "payment_order_id,starts_at,ends_at,created_at,payment_status",
        "processed_events": "event_id,subscription_id,processed_at",
    },
    "gym_payment": {
        "payment_orders": "id,subscription_id,member_id,plan_id,amount_vnd,currency,provider,"
        "created_at,paid_at,(status = 'PAID') AS is_paid,request_fingerprint,correlation_id",
        "payment_attempts": "id,payment_order_id,txn_ref,provider,provider_transaction_no,"
        "provider_response_code,provider_transaction_status,created_at,expires_at,confirmed_at,(status = 'PAID') AS is_paid",
        "outbox_events": "event_id,payment_order_id,event_type,payload,created_at",
    },
    "gym_booking": {
        "gym_classes": "id,name,instructor,starts_at,ends_at,capacity,status",
        "bookings": "id,class_id,member_id,status,booked_at,cancelled_at",
        "attendance_records": "id,member_id,staff_id,checked_in_at,local_date",
    },
}


V101_PROJECTIONS = {
    "gym_membership": {
        "users": "id,email,display_name,role,is_active,member_code,avatar_object_key,created_at",
        "membership_plans": "id,name,amount_vnd,duration_days,is_active,allows_gym,allows_group_classes",
        "subscriptions": "id,member_id,plan_id,plan_name_snapshot,amount_vnd,duration_days,currency,"
        "payment_method,allows_gym_snapshot,allows_classes_snapshot,payment_order_id,starts_at,ends_at,created_at,payment_status",
        "processed_events": "event_id,subscription_id,processed_at",
    },
    "gym_payment": {
        "payment_orders": "id,subscription_id,member_id,plan_id,amount_vnd,currency,provider,"
        "created_at,paid_at,status,request_fingerprint,correlation_id",
        "payment_attempts": "id,payment_order_id,txn_ref,provider,provider_transaction_no,"
        "provider_response_code,provider_transaction_status,created_at,expires_at,confirmed_at,status",
        "outbox_events": "event_id,payment_order_id,event_type,payload,created_at",
        "cash_receipts": "id,payment_order_id,receipt_no,amount_vnd,received_by,received_at",
    },
    "gym_booking": {
        "trainers": "id,trainer_code,full_name,specialization,is_active",
        "training_rooms": "id,name,capacity,is_active",
        "gym_classes": "id,name,instructor,trainer_id,room_id,starts_at,ends_at,capacity,status",
        "bookings": "id,class_id,member_id,status,booked_at,cancelled_at,attended_at",
        "attendance_records": "id,member_id,staff_id,checked_in_at,local_date,checked_out_at,closure_kind,legacy_record",
    },
}


def sql(compose: list[str], database: str, statement: str) -> str:
    process = subprocess.run(
        [*compose, "exec", "-T", "postgres", "psql", "-X", "-At", "-v", "ON_ERROR_STOP=1",
         "-U", "postgres", "-d", database, "-c", statement],
        check=True, text=True, capture_output=True, timeout=20,
    )
    return process.stdout.strip()


def snapshot(compose: list[str], projections: dict = PROJECTIONS) -> dict:
    evidence = {}
    for database, tables in projections.items():
        evidence[database] = {}
        for table, fields in tables.items():
            row_id = "event_id" if fields.startswith("event_id,") else "id"
            result = sql(compose, database, "SELECT json_build_object('count',count(*),'digest',"
                f"md5(coalesce(string_agg(row_to_json(fixture)::text, ',' ORDER BY {row_id}), ''))) "
                f"FROM (SELECT {fields} FROM {table}) AS fixture")
            evidence[database][table] = json.loads(result)
    return evidence


def check_v200_upgrade_invariants(compose: list[str]) -> None:
    statements = {
        "gym_membership": (
            "SELECT count(*) FROM users WHERE email_verification_required = true AND email_verified_at IS NULL",
            "SELECT count(*) FROM subscriptions WHERE payment_method NOT IN ('LEGACY','CASH','VNPAY','MOCK','SEPAY')",
        ),
        "gym_payment": (
            "SELECT count(*) FROM payment_orders WHERE provider NOT IN ('CASH','VNPAY','MOCK','SEPAY')",
        ),
        "gym_booking": (
            "SELECT count(*) FROM attendance_records WHERE legacy_record = true AND check_in_source <> 'LEGACY'",
            "SELECT count(*) FROM attendance_records WHERE legacy_record = false AND check_in_source NOT IN ('STAFF','KIOSK')",
            "SELECT count(*) FROM booking_strikes",
        ),
    }
    for database, checks in statements.items():
        for statement in checks:
            if sql(compose, database, statement) != "0":
                raise AssertionError(f"Unexpected v2.0.0 upgrade invariant violation in {database}: {statement}")


def check_backfills(compose: list[str]) -> None:
    statements = {
        "gym_membership": (
            "SELECT count(*) FROM users WHERE role = 'MEMBER' AND (member_code IS NULL OR member_code !~ '^GF[0-9]{6,}$')",
            "SELECT count(*) FROM subscriptions WHERE payment_method <> 'LEGACY' "
            "OR NOT allows_gym_snapshot OR NOT allows_classes_snapshot",
        ),
        "gym_payment": ("SELECT count(*) FROM cash_receipts",),
        "gym_booking": (
            "SELECT count(*) FROM attendance_records WHERE legacy_record = false OR checked_out_at IS NOT NULL",
            "SELECT count(*) FROM gym_classes AS c LEFT JOIN trainers AS t ON c.trainer_id = t.id "
            "WHERE t.id IS NULL OR c.instructor <> t.full_name",
        ),
    }
    for database, checks in statements.items():
        for statement in checks:
            if sql(compose, database, statement) != "0":
                raise AssertionError(f"Unexpected migration backfill in {database}: {statement}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("capture", "compare"))
    parser.add_argument("--project", required=True)
    parser.add_argument("--compose-file", type=Path, required=True)
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--baseline", choices=("rc1", "v1.0.1"), default="rc1")
    args = parser.parse_args()
    if not re.fullmatch(r"gymflow-(?:g0-audit|final-(?:upgrade|verify)(?:-[a-z0-9]+)?|v2-upgrade(?:-[a-z0-9]+)?)", args.project):
        parser.error("Use a named GymFlow upgrade verification project containing synthetic or copied data.")
    compose = ["docker", "compose", "-f", str(args.compose_file.resolve(strict=True)), "-p", args.project]
    projections = V101_PROJECTIONS if args.baseline == "v1.0.1" else PROJECTIONS
    actual = snapshot(compose, projections)
    if args.mode == "capture":
        if args.baseline == "rc1" and any(row["count"] == 0 for tables in actual.values() for row in tables.values()):
            raise AssertionError("The RC1 fixture must cover every existing table before upgrade.")
        args.evidence.write_text(json.dumps(actual, indent=2) + "\n", encoding="utf-8")
        print(f"PASS captured {args.baseline} row counts and field digests across all three databases")
    else:
        expected = json.loads(args.evidence.read_text(encoding="utf-8"))
        for database, tables in expected.items():
            for table, expected_result in tables.items():
                if actual[database][table] != expected_result:
                    raise AssertionError(f"Unexpected legacy row change: {database}.{table}")
        if args.baseline == "v1.0.1":
            check_v200_upgrade_invariants(compose)
            print("PASS v1.0.1 -> v2.0.0 row counts, preserved snapshots, legacy cohorts, and zero retroactive strikes")
        else:
            check_backfills(compose)
            print("PASS RC1 row counts, preserved fields, legacy entitlements, trainer mapping and visit history")


if __name__ == "__main__":
    main()
