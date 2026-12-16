#!/usr/bin/env bash
# Build stage-1/ with its Dockerfile, start it with -e PORT and a port mapping (2 vCPU, 3 GiB),
# measure time to first healthy response, then run the examiner suite including SIGKILL restarts.
# This is a heavy check: announce start and end in the room and run one at a time.
#   tests/stage-1/run_docker.sh [path/to/stage-1] [extra suite.py args]
set -u
here="$(cd "$(dirname "$0")" && pwd)"
src="${1:-$here/../../stage-1}"; shift || true
port="${HOST_PORT:-18180}"
tag="exposure-s1-examiner:$(date +%s)"
name="exposure-s1-examiner-$(date +%s)"
docker build -q -t "$tag" "$src" || { echo "R8: docker build failed"; exit 3; }
t0=$(date +%s.%N)
docker run -d --name "$name" --cpus 2 --memory 3g -e PORT=8080 -p "$port:8080" "$tag" >/dev/null || exit 3
until curl -fs "http://127.0.0.1:$port/health" >/dev/null 2>&1; do
  sleep 0.1
  if (( $(echo "$(date +%s.%N) - $t0 > 60" | bc) )); then echo "R11: not healthy within 60 s"; docker logs --tail 20 "$name"; docker stop "$name" >/dev/null; exit 4; fi
done
echo "R9/R11: healthy after $(echo "$(date +%s.%N) - $t0" | bc) s on -e PORT=8080 -> host $port"
python3 "$here/suite.py" --url "http://127.0.0.1:$port" --restart-cmd "docker kill -s KILL $name >/dev/null && docker start $name >/dev/null" "$@"
rc=$?
python3 "$here/score.py" --url "http://127.0.0.1:$port" --seed 1 --seed 2 --seed 3 || rc=1
docker stop "$name" >/dev/null
echo "container $name (stopped), image $tag"
exit $rc
