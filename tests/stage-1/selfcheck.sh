#!/usr/bin/env bash
# Self-check of the examiner suite against its own reference server (not the product).
# Usage: ./selfcheck.sh [extra suite.py args]
set -u
here="$(cd "$(dirname "$0")" && pwd)"
scratch="$(mktemp -d /tmp/exposure-examiner-ref.XXXXXX)"
port="${REF_PORT:-18099}"
cat > "$scratch/start.sh" <<EOS
#!/usr/bin/env bash
(cd "$here" && exec python3 refserver.py --port $port --state "$scratch/state.pkl") > "$scratch/ref.log" 2>&1 &
echo \$! > "$scratch/pid"
EOS
cat > "$scratch/restart.sh" <<EOS
#!/usr/bin/env bash
old=\$(cat "$scratch/pid"); kill -9 \$old || exit 1; while kill -0 \$old 2>/dev/null; do sleep 0.05; done
bash "$scratch/start.sh"
EOS
bash "$scratch/start.sh"
python3 "$here/suite.py" --url "http://127.0.0.1:$port" --restart-cmd "bash $scratch/restart.sh" "$@"
rc=$?
kill -9 "$(cat "$scratch/pid")" 2>/dev/null
echo "scratch dir: $scratch"
exit $rc
