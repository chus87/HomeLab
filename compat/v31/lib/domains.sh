#!/usr/bin/env bash

valid_domain(){
  python3 - "$1" <<'PY'
import re,sys
d=sys.argv[1].lower()
ok=(len(d)<=253 and '/' not in d and ':' not in d and ' ' not in d and
    re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',d))
raise SystemExit(0 if ok else 1)
PY
}

lan_network(){
  python3 - "$(config_get '.network.lan_subnet')" <<'PY'
import ipaddress,sys
try: print(ipaddress.ip_interface(sys.argv[1]).network)
except Exception: print("")
PY
}

configure_domains_interactive(){
  resolve_dependencies
  local npm_selected proxy_count
  npm_selected=$(config_get '.apps["nginx-proxy-manager"].selected')
  proxy_count=0
  while read -r candidate; do
    [[ "$(app_value "$candidate" '.proxy.enabled')" == true ]] && proxy_count=$((proxy_count+1))
  done < <(selected_apps)
  if [[ "$npm_selected" != true && -z "$(state_get '.installed["nginx-proxy-manager"].version')" ]]; then
    if (( proxy_count > 0 )) && confirm 'Hay aplicaciones publicables. ¿Añadir Nginx Proxy Manager?' S; then
      config_set '.apps["nginx-proxy-manager"].selected=true'
      npm_selected=true
    else
      warn 'No se ha seleccionado Nginx Proxy Manager. Se omite la configuración de dominios.'
      return 0
    fi
  fi

  header 'DOMINIOS Y NIVEL DE ACCESO'
  local email user base
  email=$(config_get '.admin.email')
  user=$(config_get '.admin.user')
  while true; do
    if [[ -n "$email" ]]; then
      read -r -p "Correo administrativo [$email]: " answer
      email=${answer:-$email}
    else
      read -r -p 'Correo administrativo: ' email
    fi
    email=${email,,}
    valid_email_address "$email" && break
    warn 'Introduce un correo real; no se admiten direcciones de ejemplo.'
  done
  read -r -p "Usuario administrativo [$user]: " answer
  user=${answer:-$user}
  config_set '.admin.email=$e | .admin.user=$u' --arg e "$email" --arg u "$user"

  base=$(config_get '.duckdns.base_domain')
  read -r -p "Dominio base DuckDNS (vacío = sin automatizar certificados) [$base]: " answer
  base=${answer:-$base}
  if [[ -n "$base" ]]; then
    valid_domain "$base" || die "Dominio base no válido: $base"
    config_set '.duckdns.base_domain=$d | .duckdns.enabled=true' --arg d "${base,,}"
  else
    config_set '.duckdns.base_domain="" | .duckdns.enabled=false'
  fi

  local app prefix proposed domain access default_access current
  while read -r app; do
    [[ "$(app_value "$app" '.proxy.enabled')" == true ]] || continue
    [[ "$app" == nginx-proxy-manager ]] && continue
    prefix=$(app_value "$app" '.dns.suggested_prefix')
    current=$(config_get ".apps[\"$app\"].domain")
    if [[ -n "$current" ]]; then proposed=$current; elif [[ -n "$base" ]]; then proposed="$prefix.$base"; else proposed=""; fi
    printf '\n%b%s%b\n' "$C_BOLD" "$(app_value "$app" '.name')" "$C_RESET"
    if [[ -t 0 && -t 1 && -n "$proposed" ]]; then
      read -r -e -i "$proposed" -p 'Dominio (borra para omitir): ' domain
    else
      read -r -p "Dominio [$proposed]: " domain
      domain=${domain:-$proposed}
    fi
    domain=${domain,,}
    if [[ -z "$domain" ]]; then
      config_set ".apps[\"$app\"].domain=\"\" | .apps[\"$app\"].access=\"none\""
      continue
    fi
    valid_domain "$domain" || die "Dominio no válido: $domain"
    default_access=$(app_value "$app" '.proxy.default_access')
    read -r -p "Acceso P=público, L=solo LAN, N=no publicar [${default_access^^}]: " access
    access=${access:-$default_access}; access=${access,,}
    case "$access" in p|public) access=public;; l|lan) access=lan;; n|none) access=none;; *) die 'Nivel de acceso no válido.';; esac
    config_set ".apps[\"$app\"].domain=\$d | .apps[\"$app\"].access=\$a" --arg d "$domain" --arg a "$access"
  done < <(selected_apps)
  ok 'Dominios guardados. Se aplicarán durante la instalación o con ./homelab.sh domains.'
}

npm_api_login(){
  local email=$1 password=$2 response
  response=$(jq -nc --arg identity "$email" --arg secret "$password" '{identity:$identity,secret:$secret}' |
    curl -fsS --connect-timeout 5 --max-time 20 \
      -H 'Content-Type: application/json' -X POST 'http://127.0.0.1:81/api/tokens' \
      --data-binary @- 2>/dev/null || true)
  jq -r '.token // empty' <<< "$response"
}

npm_auth_header_file(){
  local file
  file=$(mktemp --tmpdir="$STATE_DIR" '.npm-header.XXXXXX')
  chmod 600 "$file"
  printf 'Authorization: Bearer %s\n' "$NPM_TOKEN" > "$file"
  printf '%s' "$file"
}

npm_api_get(){ (
  local header
  header=$(npm_auth_header_file)
  trap 'rm -f "$header"' EXIT
  curl -fsS --connect-timeout 5 --max-time 30 -H "@$header" "http://127.0.0.1:81/api$1"
); }

npm_api_write(){ (
  local method=$1 path=$2 payload=$3 header
  header=$(npm_auth_header_file)
  trap 'rm -f "$header"' EXIT
  printf '%s' "$payload" | curl -fsS --connect-timeout 5 --max-time 240 \
    -H "@$header" -H 'Content-Type: application/json' \
    -X "$method" "http://127.0.0.1:81/api$path" --data-binary @-
); }

npm_api_delete(){ (
  local path=$1 header
  header=$(npm_auth_header_file)
  trap 'rm -f "$header"' EXIT
  curl -fsS --connect-timeout 5 --max-time 60 -H "@$header" \
    -X DELETE "http://127.0.0.1:81/api$path"
); }

duckdns_update_secure(){ (
  local label=$1 token=$2 config
  [[ "$label" =~ ^[A-Za-z0-9-]+$ ]] || return 2
  [[ "$token" =~ ^[A-Za-z0-9._-]+$ ]] || return 2
  config=$(mktemp --tmpdir="$STATE_DIR" '.duckdns-curl.XXXXXX')
  trap 'rm -f "$config"' EXIT
  chmod 600 "$config"
  {
    printf 'url = "https://www.duckdns.org/update"\n'
    printf 'get\n'
    printf 'data-urlencode = "domains=%s"\n' "$label"
    printf 'data-urlencode = "token=%s"\n' "$token"
    printf 'data-urlencode = "ip="\n'
    printf 'fail\nsilent\nshow-error\nconnect-timeout = 10\nmax-time = 30\n'
  } > "$config"
  curl --config "$config"
); }

configure_duckdns_and_certificate(){
  local base token_file token label result providers certificates payload response
  base=$(config_get '.duckdns.base_domain')
  [[ -n "$base" && "$base" == *.duckdns.org ]] || { echo 0; return; }

  token_file=/etc/homelab/secrets/duckdns-token
  if as_root test -r "$token_file"; then
    token=$(as_root cat "$token_file")
  else
    read -r -s -p 'Token de DuckDNS (vacío = omitir certificado): ' token
    printf '\n'
  fi
  [[ -n "$token" ]] || { echo 0; return; }

  label=${base%.duckdns.org}
  result=$(duckdns_update_secure "$label" "$token" || true)
  [[ "$result" == OK ]] || die 'DuckDNS ha rechazado el dominio o el token.'

  as_root install -d -m 0700 -o root -g root /etc/homelab/secrets
  local tmp; tmp=$(mktemp); printf '%s\n' "$token" > "$tmp"
  as_root install -m 0600 -o root -g root "$tmp" "$token_file"; rm -f "$tmp"
  install_duckdns_timer "$label" "$token_file"

  certificates=$(npm_api_get '/nginx/certificates?expand=owner')
  CERTIFICATE_ID=$(jq -r --arg w "*.$base" '.[]|select(.domain_names|index($w))|.id' <<< "$certificates" | head -n1)
  [[ -n "$CERTIFICATE_ID" ]] && { echo "$CERTIFICATE_ID"; return; }

  providers=$(npm_api_get '/nginx/certificates/dns-providers')
  jq -e '.[]|select((.id // .name)=="duckdns")' <<< "$providers" >/dev/null || \
    die 'La versión instalada de NPM no anuncia el proveedor DNS DuckDNS.'

  payload=$(jq -nc --arg base "$base" --arg wildcard "*.$base" \
    --arg email "$(config_get '.admin.email')" \
    --arg credentials "dns_duckdns_token=$token" '{
      provider:"letsencrypt",
      nice_name:("Homelab DuckDNS - "+$base),
      domain_names:[$base,$wildcard],
      meta:{
        letsencrypt_email:$email,letsencrypt_agree:true,dns_challenge:true,
        dns_provider:"duckdns",dns_provider_credentials:$credentials,
        propagation_seconds:120
      }
    }')
  response=$(npm_api_write POST '/nginx/certificates' "$payload" || true)
  CERTIFICATE_ID=$(jq -r '.id // 0' <<< "$response")
  [[ "$CERTIFICATE_ID" != 0 ]] || { jq . <<< "$response" 2>/dev/null || true; die 'No se pudo solicitar el certificado de DuckDNS.'; }
  echo "$CERTIFICATE_ID"
}

apply_pihole_records(){
  [[ -n "$(state_get '.installed["pihole"].version')" ]] || return 0
  docker_root inspect pihole >/dev/null 2>&1 || return 0
  local current_file selected_file previous_file new_json current_json app domain ip
  current_file=$(mktemp); selected_file=$(mktemp); previous_file=$(mktemp)
  docker_root exec pihole pihole-FTL --config dns.hosts > "$current_file"
  state_get '.managed.dns_domains[]?' > "$previous_file" || true
  ip=$(config_get '.network.server_ip')
  while read -r app; do
    domain=$(config_get ".apps[\"$app\"].domain")
    [[ -n "$domain" && "$(config_get ".apps[\"$app\"].access")" != none ]] && printf '%s\t%s\n' "$ip" "$domain" >> "$selected_file"
  done < <(selected_apps)

  new_json=$(python3 - "$current_file" "$selected_file" "$previous_file" <<'PY'
import json,re,sys
from pathlib import Path
raw=Path(sys.argv[1]).read_text(errors='replace')
m=re.search(r'\[[\s\S]*\]',raw)
current=json.loads(m.group(0)) if m else []
managed=[]
for line in Path(sys.argv[2]).read_text().splitlines():
    if line.strip():
        ip,domain=line.split('\t',1); managed.append((ip,domain))
previous={x.strip().lower() for x in Path(sys.argv[3]).read_text().splitlines() if x.strip()}
names=previous | {d.lower() for _,d in managed}
out=[]
for item in current:
    parts=str(item).split()
    if {x.lower() for x in parts[1:]} & names: continue
    out.append(str(item))
out += [f"{ip} {domain}" for ip,domain in managed]
print(json.dumps(out,separators=(',',':')))
PY
)
  docker_root exec pihole pihole-FTL --config dns.hosts "$new_json" >/dev/null
  docker_root exec pihole pihole reloaddns >/dev/null 2>&1 || true
  current_json=$(jq -Rsc 'split("\n") | map(select(length>0) | split("\t")[1])' "$selected_file")
  state_set '.managed.dns_domains=$domains' --argjson domains "$current_json"
  rm -f "$current_file" "$selected_file" "$previous_file"
  ok 'Registros DNS locales actualizados en Pi-hole.'
}

backup_npm_before_domains(){
  [[ -n "$(state_get '.installed["nginx-proxy-manager"].version')" ]] || return 0
  [[ "$(app_value nginx-proxy-manager '.backup.supported')" == true ]] || return 0
  info 'Creando backup verificado de Nginx Proxy Manager antes de modificar dominios.'
  backup_single_app nginx-proxy-manager "$(date '+%Y-%m-%d_%H-%M-%S')" pre-domain-config
}


cleanup_managed_proxy_hosts(){
  local app old_id old_domain selected current_domain current_access current_id
  while IFS=$'\t' read -r app old_id old_domain; do
    [[ -n "$app" && -n "$old_id" ]] || continue
    selected=$(config_get ".apps[\"$app\"].selected")
    current_domain=$(config_get ".apps[\"$app\"].domain")
    current_access=$(config_get ".apps[\"$app\"].access")
    if [[ "$selected" == true && -n "$current_domain" && "$current_access" != none && "$current_domain" == "$old_domain" ]]; then
      continue
    fi
    info "Retirando Proxy Host gestionado anteriormente: $old_domain"
    if npm_api_delete "/nginx/proxy-hosts/$old_id" >/dev/null; then
      state_set ".managed.proxy_hosts[\"$app\"]=null | del(.managed.proxy_hosts[\"$app\"] )"
    else
      warn "No se pudo retirar automáticamente el Proxy Host $old_domain (ID $old_id)."
    fi
  done < <(jq -r '.managed.proxy_hosts | to_entries[]? | [.key,(.value.id|tostring),.value.domain] | @tsv' "$STATE_FILE")
}

write_domain_docs(){
  local root app domain access host port report
  root=$(config_get '.local_root')
  report="$root/CONFIGURACION-DOMINIOS.md"
  {
    printf '# Configuración de dominios\n\n'
    printf 'Generado: `%s`\n\n' "$(date --iso-8601=seconds)"
    printf 'IP LAN: `%s`\n\n' "$(config_get '.network.server_ip')"
    printf '| Aplicación | Dominio | Acceso | Destino |\n|---|---|---|---|\n'
    while read -r app; do
      [[ "$(app_value "$app" '.proxy.enabled')" == true ]] || continue
      domain=$(config_get ".apps[\"$app\"].domain")
      access=$(config_get ".apps[\"$app\"].access")
      [[ -n "$domain" && "$access" != none ]] || continue
      host=$(app_value "$app" '.proxy.host'); port=$(app_value "$app" '.proxy.port')
      mkdir -p "$root/$app"
      printf '| %s | `https://%s` | %s | `%s:%s` |\n' "$(app_value "$app" '.name')" "$domain" "$access" "$host" "$port"
      cat > "$root/$app/PROXY-HOSTS.md" <<EOF
# $(app_value "$app" '.name')

- Dominio: \`$domain\`
- Acceso: \`$access\`
- Scheme: \`http\`
- Forward Hostname/IP: \`$host\`
- Forward Port: \`$port\`
- WebSockets: \`$(app_value "$app" '.proxy.websocket')\`
- Registro Pi-hole: \`$(config_get '.network.server_ip') $domain\`

El fichero puede modificarse manualmente. La fuente declarativa es:
\`$HOMELAB_ROOT/apps/$app/app.json\`.
EOF
    done < <(selected_apps)
  } > "$report"
  chmod 600 "$report"
}

apply_domains(){
  local npm_version email password schema existing cert_id app domain access host port websocket advanced existing_id payload response method path subnet base hook use_cert managed_id managed_domain returned_id
  npm_version=$(state_get '.installed["nginx-proxy-manager"].version')
  [[ -n "$npm_version" ]] || { info 'NPM no está instalado; se omiten Proxy Hosts.'; return 0; }
  project_running nginx-proxy-manager || { warn 'NPM no está ejecutándose; no se aplican dominios.'; return 1; }

  email=$(config_get '.admin.email')
  [[ -n "$email" ]] || { warn 'No se ha configurado correo administrativo de NPM.'; return 1; }
  password=$(secret_get nginx-proxy-manager NPM_ADMIN_PASSWORD 36)
  NPM_TOKEN=$(npm_api_login "$email" "$password")
  if [[ -z "$NPM_TOKEN" ]]; then
    read -r -s -p 'Contraseña actual de Nginx Proxy Manager: ' password; printf '\n'
    NPM_TOKEN=$(npm_api_login "$email" "$password")
    [[ -n "$NPM_TOKEN" ]] || die 'No se pudo autenticar en Nginx Proxy Manager.'
    secret_set nginx-proxy-manager NPM_ADMIN_PASSWORD "$password"
  fi

  schema=$(curl -fsS --connect-timeout 5 --max-time 20 http://127.0.0.1:81/api/schema)
  grep -q 'proxy-hosts' <<< "$schema" || die 'La API de NPM no coincide con la esperada.'
  backup_npm_before_domains
  cert_id=$(configure_duckdns_and_certificate | tail -n1)
  apply_pihole_records
  existing=$(npm_api_get '/nginx/proxy-hosts?expand=owner,access_list,certificate')
  cleanup_managed_proxy_hosts
  existing=$(npm_api_get '/nginx/proxy-hosts?expand=owner,access_list,certificate')
  subnet=$(lan_network)

  while read -r app; do
    [[ "$(app_value "$app" '.proxy.enabled')" == true ]] || continue
    domain=$(config_get ".apps[\"$app\"].domain")
    access=$(config_get ".apps[\"$app\"].access")
    [[ -n "$domain" && "$access" != none ]] || continue

    host=$(app_value "$app" '.proxy.host')
    port=$(app_value "$app" '.proxy.port')
    websocket=$(app_value "$app" '.proxy.websocket')
    advanced=''
    [[ -r "$(dirname "$(manifest "$app")")/nginx-advanced.conf" ]] && advanced=$(<"$(dirname "$(manifest "$app")")/nginx-advanced.conf")
    if [[ "$access" == lan ]]; then
      [[ -n "$subnet" ]] || die 'No se pudo calcular la subred LAN.'
      advanced+=$'\n'"allow $subnet;"$'\n''deny all;'
    fi

    use_cert=0
    base=$(config_get '.duckdns.base_domain')
    if [[ "$cert_id" != 0 && -n "$base" && "$domain" == *".$base" && "${domain%.$base}" != *.* ]]; then use_cert=$cert_id; fi

    payload=$(jq -nc --arg d "$domain" --arg host "$host" --arg advanced "$advanced" \
      --argjson port "$port" --argjson ws "$websocket" --argjson cert "$use_cert" '{
        domain_names:[$d],forward_scheme:"http",forward_host:$host,forward_port:$port,
        access_list_id:0,certificate_id:$cert,ssl_forced:($cert>0),caching_enabled:false,
        block_exploits:true,advanced_config:$advanced,
        meta:{letsencrypt_agree:false,dns_challenge:false},
        allow_websocket_upgrade:$ws,http2_support:($cert>0),
        hsts_enabled:($cert>0),hsts_subdomains:false,enabled:true,locations:[]
      }')
    existing_id=$(jq -r --arg d "$domain" '.[]|select(.domain_names|index($d))|.id' <<< "$existing" | head -n1)
    managed_id=$(state_get ".managed.proxy_hosts[\"$app\"].id")
    if [[ -n "$existing_id" && -n "$managed_id" && "$existing_id" != "$managed_id" ]]; then
      warn "$domain existe en NPM pero no coincide con el host gestionado por el instalador; se conserva sin cambios."
      continue
    elif [[ -n "$existing_id" && -z "$managed_id" ]]; then
      warn "$domain ya existe en NPM y no fue creado por este instalador; se conserva sin cambios."
      continue
    fi
    if [[ -n "$existing_id" ]]; then method=PUT; path="/nginx/proxy-hosts/$existing_id"
    else method=POST; path='/nginx/proxy-hosts'; fi
    response=$(npm_api_write "$method" "$path" "$payload" || true)
    returned_id=$(jq -r '.id // empty' <<< "$response")
    [[ -n "$returned_id" ]] || { error "NPM rechazó $domain"; jq . <<< "$response" 2>/dev/null || true; continue; }
    state_set ".managed.proxy_hosts[\"$app\"]={id:\$id,domain:\$domain}" --argjson id "$returned_id" --arg domain "$domain"
    ok "Proxy Host configurado: $domain"

    hook="$(dirname "$(manifest "$app")")/hooks/post_domain.sh"
    [[ -x "$hook" ]] && APP_DIR="$(config_get '.local_root')/$app" APP_DOMAIN="$domain" "$hook"
  done < <(selected_apps)
  write_domain_docs
}


_domains_impl(){
  configure_domains_interactive
  apply_domains
}

cmd_domains(){ with_maintenance_lock 1800 _domains_impl; }
