# Exposure Stage 2

From this folder run

```sh
docker build -t exposure-2 .
docker run --name exposure-2 -p 8080:8080 -e PORT=8080 exposure-2
```

GET /health indicates readiness. Initialize with POST /_test/reset.
Restart the same container with `docker restart exposure-2` to retain
the SQLite journal at /app/fleet.db. Treat exports as confidential.
Their checksum detects corruption but does not authenticate the sender.

The default planner ranks net risk reduction over the next maintenance interval.
Add `-e POLICY=baseline` before the image name in docker run for the Stage 2 shared-slot starting policy.

Open http://localhost:8080/dashboard after initializing the service.
Use the ops token from reset to read the fleet. Choose an ecosystem to
filter rows, Refresh to update and Sign out to clear the session.
Stage 1 export documents can be posted directly to /_test/import.
