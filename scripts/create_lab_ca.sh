#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

fail() {
  printf 'Error: %s\n' "$1" >&2
  exit 1
}

if [[ $# -ne 1 || "$1" != /* ]]; then
  fail "Usage: $0 /absolute/path/on-encrypted-offline-storage"
fi

command -v openssl >/dev/null || fail "OpenSSL is required."
command -v realpath >/dev/null || fail "realpath is required."

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
project_root="$(realpath -- "$script_dir/..")"
output_dir="$(realpath -m -- "$1")"

case "$output_dir" in
  "$project_root"|"$project_root"/*)
    fail "CA output must be outside the project directory."
    ;;
esac

[[ ! -e "$output_dir" ]] || fail "Output path already exists; choose a new empty path."
mkdir -m 0700 -- "$output_dir"
chmod 0700 -- "$output_dir"

extensions_file=""
cleanup() {
  if [[ -n "$extensions_file" ]]; then
    rm -f -- "$extensions_file"
  fi
  rm -f -- "$output_dir/rke2-intermediate-ca.csr" "$output_dir/workload-intermediate-ca.csr"
}
trap cleanup EXIT
generation_failed() {
  local status=$?
  printf "CA generation failed; do not use partial output at %s.\\n" "$output_dir" >&2
  exit "$status"
}
trap generation_failed ERR

printf '%s\n' \
  "Generating a 20-year root, 15-year RKE2 intermediate, and 10-year workload intermediate." \
  "OpenSSL will prompt for passphrases; choose strong, unique values and keep the output offline." \
  "No private key is written to the project directory."

openssl genpkey \
  -algorithm RSA \
  -aes-256-cbc \
  -pkeyopt rsa_keygen_bits:4096 \
  -out "$output_dir/root-ca.key"

openssl req \
  -x509 \
  -new \
  -sha256 \
  -days 7300 \
  -key "$output_dir/root-ca.key" \
  -out "$output_dir/root-ca.pem" \
  -subj "/CN=Home-Lab-Root-CA" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:2" \
  -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -addext "subjectKeyIdentifier=hash" \
  -addext "authorityKeyIdentifier=keyid:always"

extensions_file="$(mktemp "$output_dir/.ca-extensions.XXXXXX")"
cat >"$extensions_file" <<'EOF'
[rke2_intermediate]
basicConstraints=critical,CA:TRUE,pathlen:1
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer

[workload_intermediate]
basicConstraints=critical,CA:TRUE,pathlen:0
keyUsage=critical,keyCertSign,cRLSign
subjectKeyIdentifier=hash
authorityKeyIdentifier=keyid,issuer
EOF

issue_intermediate() {
  local name="$1"
  local subject="$2"
  local days="$3"
  local extension="$4"

  openssl genpkey \
    -algorithm RSA \
    -aes-256-cbc \
    -pkeyopt rsa_keygen_bits:4096 \
    -out "$output_dir/${name}-intermediate-ca.key"

  openssl req \
    -new \
    -sha256 \
    -key "$output_dir/${name}-intermediate-ca.key" \
    -out "$output_dir/${name}-intermediate-ca.csr" \
    -subj "/CN=Home-Lab-${subject}-Intermediate-CA"

  openssl x509 \
    -req \
    -sha256 \
    -days "$days" \
    -in "$output_dir/${name}-intermediate-ca.csr" \
    -CA "$output_dir/root-ca.pem" \
    -CAkey "$output_dir/root-ca.key" \
    -CAcreateserial \
    -out "$output_dir/${name}-intermediate-ca.pem" \
    -extfile "$extensions_file" \
    -extensions "$extension"
}

issue_intermediate rke2 RKE2 5475 rke2_intermediate
issue_intermediate workload Workload 3650 workload_intermediate

openssl verify \
  -CAfile "$output_dir/root-ca.pem" \
  "$output_dir/rke2-intermediate-ca.pem" \
  "$output_dir/workload-intermediate-ca.pem"

printf 'CA certificates created and verified in %s\n' "$output_dir"
printf 'Private keys are passphrase-encrypted. Keep this directory on encrypted offline storage.\n'
