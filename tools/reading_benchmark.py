"""Opt-in integration benchmark. Only uses a temporary table on the disposable server."""
from time import perf_counter
from statistics import median
from workbench.backend.reading import filter_clause


def benchmark(connection):
    with connection.cursor() as cur:
        cur.execute("CREATE TEMPORARY TABLE bench_reading(id BIGINT PRIMARY KEY)")
        for size in (1000, 10000, 100000):
            cur.execute("DELETE FROM bench_reading")
            for start in range(1, size+1, 1000):
                cur.executemany("INSERT INTO bench_reading VALUES (%s)", [(i,) for i in range(start,start+1000)])
            for dense in (True, False):
                ids = list(range(1, size*95//100+1)) if dense else [i for i in range(1,size+1) if i%20]
                for optimized in (False, True):
                    samples = []
                    for _ in range(3):
                        start = perf_counter()
                        if optimized:
                            sql, params = filter_clause(ids, False)
                        else:
                            sql, params = "id NOT IN (" + ",".join(["%s"]*len(ids)) + ")", tuple(ids)
                        cur.execute("SELECT COUNT(*) FROM bench_reading WHERE "+sql, params)
                        assert cur.fetchone()[0] == size-len(ids)
                        cur.execute("SELECT id FROM bench_reading WHERE "+sql+" ORDER BY id DESC LIMIT 12", params)
                        step = 1 if dense else 20
                        assert [r[0] for r in cur.fetchall()] == [size-i*step for i in range(12)]
                        samples.append((perf_counter()-start)*1000)
                    print(size, "dense" if dense else "sparse", "new" if optimized else "old",
                          len(params), round(median(samples), 2), "ms", flush=True)
