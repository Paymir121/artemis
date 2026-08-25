from concurrent.futures import ThreadPoolExecutor

import api.server as server


def test_run_executor_is_dedicated_single_worker():
    assert isinstance(server._run_executor, ThreadPoolExecutor)
    assert server._run_executor._max_workers == 1


def test_browse_executor_is_dedicated_single_worker():
    assert isinstance(server._browse_executor, ThreadPoolExecutor)
    assert server._browse_executor._max_workers == 1
