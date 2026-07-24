#!/usr/bin/env bash

cmd_docs(){
  python3 "$HOMELAB_ROOT/tools/generate_docs.py" >/dev/null
  ok 'Documentación del catálogo regenerada: docs/APPLICATIONS.md'
}
