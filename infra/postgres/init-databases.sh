#!/bin/sh
set -eu

create_database() {
    database="$1"
    password="$2"
    psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname postgres \
        --set=db_name="$database" --set=db_password="$password" <<'SQL'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'db_name', :'db_password') \gexec
SELECT format('CREATE DATABASE %I OWNER %I', :'db_name', :'db_name') \gexec
SELECT format('REVOKE CONNECT ON DATABASE %I FROM PUBLIC', :'db_name') \gexec
SQL
}

create_database gym_membership "$MEMBERSHIP_DB_PASSWORD"
create_database gym_payment "$PAYMENT_DB_PASSWORD"
create_database gym_booking "$BOOKING_DB_PASSWORD"
