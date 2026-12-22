# API contract

Base URL prefix: `/api/v1`. JSON. Passenger request routes require `X-Person-ID` (development placeholder only).

`POST /requests`
```json
{"route_id":1,"source_station_id":10,"destination_station_id":50,"passenger_count":1}
```
Returns 201 request object; 409 duplicate; 422 invalid route/station.

`POST /allocations/evaluate`
```json
{"route_id":1}
```
`route_id` is optional/null to evaluate all routes.

`POST /allocations/{allocation_id}/assign-bus`
```json
{"additional_bus_id":4}
```
Returns allocation state or 409 if unavailable/incompatible.

`POST /allocations/{allocation_id}/mark-served` currently returns 501 until actual boarding/service confirmation is implemented. This avoids equating assignment with completed service.

Error responses use FastAPI `detail` payloads. Swagger is at `/docs`.
