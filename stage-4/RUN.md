# Exposure Stage 4

From this folder run

```sh
docker build -t exposure-4 .
docker run --name exposure-4 -p 8080:8080 -e PORT=8080 exposure-4
```

GET /health indicates readiness. Initialize with POST /_test/reset.
Restart the same container with `docker restart exposure-4` to retain
the SQLite journal at /app/fleet.db. Treat exports as confidential.
Their checksum detects corruption but does not authenticate the sender.

The default planner ranks net risk reduction over the next maintenance interval.
Add `-e POLICY=baseline` before the image name in docker run for the Stage 4 dependency-aware starting policy.

Open http://localhost:8080/dashboard after initializing the service.
Use the ops token from reset to read the fleet. Choose an ecosystem to
filter rows, Refresh to update and Sign out to clear the session.
Stage 1, 2 and 3 export documents can be posted directly to /_test/import.
