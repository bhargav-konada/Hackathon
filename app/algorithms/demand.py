from collections import defaultdict

def buses_required(passengers: int, capacity: int = 50, minimum: int = 25) -> int:
    if passengers < minimum:
        return 0
    return passengers // capacity + (1 if passengers % capacity >= minimum else 0)

def segment_loads(route_stations: list[int], source: int, destination: int, passengers: int):
    try:
        start, end = route_stations.index(source), route_stations.index(destination)
    except ValueError as exc:
        raise ValueError("OD station is absent from the database route-stop sequence") from exc
    if start == end:
        raise ValueError("Source and destination must differ")
    step = 1 if end > start else -1
    return [(route_stations[i], route_stations[i + step], passengers) for i in range(start, end, step)]

def aggregate_segments(route_stations, od_rows):
    loads = defaultdict(int)
    for source, destination, count in od_rows:
        for a, b, n in segment_loads(route_stations, source, destination, count):
            loads[(a, b)] += n
    return dict(loads)
