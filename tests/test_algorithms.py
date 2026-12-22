from app.algorithms.demand import buses_required, segment_loads

def test_bus_quantity():
    assert {n:buses_required(n) for n in [20,25,50,60,75,100,105,125,175]} == {20:0,25:1,50:1,60:1,75:2,100:2,105:2,125:3,175:4}

def test_intermediate_segment_direction():
    route=[10,20,30,40,50]
    assert segment_loads(route,10,50,40)==[(10,20,40),(20,30,40),(30,40,40),(40,50,40)]
    assert segment_loads(route,30,50,20)==[(30,40,20),(40,50,20)]
    assert segment_loads(route,50,10,8)==[(50,40,8),(40,30,8),(30,20,8),(20,10,8)]
