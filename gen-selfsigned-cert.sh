#!/usr/bin/env bash
#
# gen-selfsigned-cert.sh - generate a self-signed TLS server certificate.
# Requires: bash 4+, openssl 1.1.1+

set -euo pipefail

usage() {
    cat <<EOF
Usage: ${0##*/} [options] NAME [NAME...]

NAME is a DNS name, wildcard (*.example.lan), IPv4 or IPv6 address.
Every NAME becomes a subjectAltName; the first is also used as the CN.

Options:
  -o DIR     output directory           (default: current directory)
  -b NAME    output file basename       (default: server)
  -d DAYS    validity in days           (default: 730)
  -t TYPE    key type: ec | rsa         (default: ec = P-256; rsa = 3072 bit)
  -f         overwrite existing files
  -h         show this help

Output:
  DIR/BASENAME.key   private key, PEM, unencrypted, mode 0600
  DIR/BASENAME.crt   certificate, PEM, mode 0644

Example:
  ${0##*/} -o /etc/ssl/local web.lan localhost 192.168.1.10
EOF
}

die() { printf '%s: %s\n' "${0##*/}" "$*" >&2; exit 1; }

out_dir=.
base=server
days=730
key_type=ec
force=0

while getopts ':o:b:d:t:fh' opt; do
    case $opt in
        o) out_dir=$OPTARG ;;
        b) base=$OPTARG ;;
        d) days=$OPTARG ;;
        t) key_type=$OPTARG ;;
        f) force=1 ;;
        h) usage; exit 0 ;;
        :) die "option -$OPTARG requires an argument" ;;
        *) die "unknown option -$OPTARG (use -h for help)" ;;
    esac
done
shift $((OPTIND - 1))

(($# > 0)) || { usage >&2; exit 2; }
command -v openssl >/dev/null || die "openssl not found"
[[ $days =~ ^[1-9][0-9]{0,4}$ ]] || die "invalid number of days: $days"
[[ -n $base && $base != */* ]] || die "invalid basename: $base"

case $key_type in
    ec)  key_args=(-newkey ec -pkeyopt ec_paramgen_curve:P-256)
         key_usage=digitalSignature ;;
    rsa) key_args=(-newkey rsa:3072)
         key_usage=digitalSignature,keyEncipherment ;;
    *)   die "invalid key type: $key_type (expected ec or rsa)" ;;
esac

# Classify each name as IP or DNS and build the SAN list.
label='[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?'
dns_re="^(\*\.)?${label}(\.${label})*$"
san=
for name in "$@"; do
    if [[ $name =~ ^[0-9.]+$ || $name =~ ^[0-9A-Fa-f.]*:[0-9A-Fa-f:.]*$ ]]; then
        san+="${san:+,}IP:$name"
    elif [[ $name =~ $dns_re && ${#name} -le 253 ]]; then
        san+="${san:+,}DNS:$name"
    else
        die "invalid DNS name or IP address: $name"
    fi
done

mkdir -p -- "$out_dir"
key_file=$out_dir/$base.key
crt_file=$out_dir/$base.crt
if ((!force)); then
    for f in "$key_file" "$crt_file"; do
        [[ ! -e $f ]] || die "$f already exists (use -f to overwrite)"
    done
fi

# Build in a private directory on the same filesystem, then move into place, so
# a failure never leaves a partial or mismatched key/certificate pair.
umask 077
tmp=$(mktemp -d -- "$out_dir/.gencert.XXXXXX")
trap 'rm -rf -- "$tmp"' EXIT

# A standalone config avoids inheriting CA:TRUE from the system openssl.cnf.
# The CN is limited to 64 characters by X.520; clients validate the SAN only.
cat >"$tmp/req.cnf" <<EOF
[req]
prompt             = no
distinguished_name = dn
x509_extensions    = ext

[dn]
CN = ${1:0:64}

[ext]
basicConstraints     = critical,CA:FALSE
keyUsage             = critical,$key_usage
extendedKeyUsage     = serverAuth
subjectKeyIdentifier = hash
subjectAltName       = $san
EOF

openssl req -x509 -sha256 -nodes -days "$days" -config "$tmp/req.cnf" \
    "${key_args[@]}" -keyout "$tmp/key" -out "$tmp/crt" 2>"$tmp/log" ||
    { cat "$tmp/log" >&2; die "certificate generation failed"; }

chmod 0600 "$tmp/key"
chmod 0644 "$tmp/crt"
mv -f -- "$tmp/key" "$key_file"
mv -f -- "$tmp/crt" "$crt_file"

printf 'Private key: %s\nCertificate: %s\n\n' "$key_file" "$crt_file"
openssl x509 -in "$crt_file" -noout -subject -dates -fingerprint -sha256 \
    -ext subjectAltName
