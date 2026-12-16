# Exposure Stage 1

From this folder run

```sh
docker build -t exposure-1 .
docker run --name exposure-1 -p 8080:8080 -e PORT=8080 exposure-1
```

GET /health indicates readiness. Initialize with POST /_test/reset.
Restart the same container with `docker restart exposure-1` to retain
the SQLite journal at /app/fleet.db. Treat exports as confidential.
Their checksum detects corruption but does not authenticate the sender.

The default planner ranks net risk reduction over the next maintenance interval.
Add `-e POLICY=baseline` before the image name in docker run for the §14 policy.
