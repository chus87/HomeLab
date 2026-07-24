#!/usr/bin/env bash
set -Eeuo pipefail
source "$HOMELAB_LIB_DIR/backup-api.sh"
bassert_file "$RESTORE_SOURCE/database.sql"

root_password=$(benv MARIADB_ROOT_PASSWORD)
db_name=$(benv MYSQL_DATABASE)
db_user=$(benv MYSQL_USER)
[[ "$db_name" =~ ^[A-Za-z0-9_]+$ ]] || bfatal 'Nombre de base de datos no válido.'
[[ "$db_user" =~ ^[A-Za-z0-9_]+$ ]] || bfatal 'Usuario de base de datos no válido.'

credentials_path=/tmp/homelab-restore-my.cnf
cleanup_credentials(){
  bcompose exec -T database rm -f "$credentials_path" >/dev/null 2>&1 || true
}
trap cleanup_credentials EXIT INT TERM

bcompose stop >/dev/null 2>&1 || true
brsync_restore "$RESTORE_SOURCE/html" "$(benv NEXTCLOUD_HTML_LOCATION)"
brestore_tree data "$RESTORE_SOURCE/data" "$(benv NEXTCLOUD_DATA_LOCATION)"
bcompose up -d database redis >/dev/null

credentials=$(printf '[client]\nuser=root\npassword=%s\n' "$root_password")
printf '%s' "$credentials" | bcompose exec -T database sh -c \
  'umask 077; cat > /tmp/homelab-restore-my.cnf'

ready=0
for _ in $(seq 1 90); do
  if bcompose exec -T database mariadb-admin --defaults-extra-file="$credentials_path" \
      ping -h 127.0.0.1 --silent >/dev/null 2>&1; then
    ready=1
    break
  fi
  sleep 2
done
(( ready == 1 )) || bfatal 'MariaDB no quedó preparada para la restauración.'

sql=$(printf 'DROP DATABASE IF EXISTS `%s`; CREATE DATABASE `%s` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci; GRANT ALL ON `%s`.* TO '\''%s'\''@'\''%%'\''; FLUSH PRIVILEGES;' \
  "$db_name" "$db_name" "$db_name" "$db_user")
printf '%s\n' "$sql" | bcompose exec -T database \
  mariadb --defaults-extra-file="$credentials_path"
bcompose exec -T database mariadb --defaults-extra-file="$credentials_path" "$db_name" \
  < "$RESTORE_SOURCE/database.sql"

cleanup_credentials
trap - EXIT INT TERM
bcompose up -d nextcloud cron >/dev/null
