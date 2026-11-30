# Copyright (C) 2021 Ikomia SAS
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""
Regression tests for roadmap item 0.3: CTextStreamIO blocking calls must release the GIL.

CPyTextStreamIO::readNext / readFull (IkomiaCore/PyDataProcess/IO/CTextStreamIOWrap.cpp) wait on a
condition variable. If they hold the GIL, no other Python thread can run, including the thread
that feeds the stream. The bindings wrap those waits in CPyAllowThreads; these tests fail with any
pydataprocess build older than that fix.
"""

import logging
import subprocess
import sys
import tempfile
import textwrap
import threading
import time

import pytest

from ikomia.dataprocess import pydataprocess as dp
from ikomia.dataprocess.io.textstreamIO import TextStreamIO

logger = logging.getLogger(__name__)

def test_read_next_lets_python_feeder_run():
    """read_next(1.0) must return data fed by another Python thread after 0.1 s, not time out."""
    io_stream = dp.CTextStreamIO()
    feed_times = []

    def feeder():
        time.sleep(0.1)
        feed_times.append(time.perf_counter())
        io_stream.feed("hello")

    thread = threading.Thread(target=feeder)
    start = time.perf_counter()
    thread.start()
    chunk = io_stream.read_next(1.0)
    elapsed = time.perf_counter() - start
    thread.join()
    logger.info("read_next returned %r after %.3fs, feeder ran at %.3fs", chunk, elapsed, feed_times[0] - start)

    assert chunk == "hello", f"read_next timed out ({elapsed:.3f}s): the feeder thread could not get the GIL"
    assert elapsed < 0.5, f"read_next took {elapsed:.3f}s: the feeder thread was blocked"


def test_read_full_does_not_deadlock_with_python_feeder():
    """read_full() must return once another Python thread feeds and closes the stream.

    Runs in a subprocess: a deadlock holds the GIL forever, so it can't be timed out in-process.
    """
    code = textwrap.dedent(
        """
        import threading, time
        from ikomia.dataprocess import pydataprocess as dp
        io_stream = dp.CTextStreamIO()
        def feeder():
            time.sleep(0.1)
            io_stream.feed("hello")
            io_stream.close()
        threading.Thread(target=feeder, daemon=True).start()
        print(repr(io_stream.read_full()))
        """
    )
    # Run outside the source tree so the installed ikomia package (with its native libs) is imported
    with tempfile.TemporaryDirectory() as cwd:
        try:
            result = subprocess.run(
                [sys.executable, "-c", code], cwd=cwd, capture_output=True, text=True, timeout=10
            )
        except subprocess.TimeoutExpired:
            pytest.fail("read_full() deadlocked: the feeder thread could not get the GIL")

    assert result.returncode == 0, f"subprocess failed:\n{result.stderr}"
    assert result.stdout.strip().endswith("'hello'"), f"unexpected output: {result.stdout!r}"


def _spin(duration: float) -> int:
    count = 0
    end = time.perf_counter() + duration
    while time.perf_counter() < end:
        count += 1
    return count


def test_stream_reader_does_not_starve_other_threads():
    """While stream() waits on an idle stream, a CPU-bound Python thread must keep most of its throughput."""
    duration = 1.0
    baseline = _spin(duration)

    io_stream = TextStreamIO()
    results = []

    def feeder():
        time.sleep(duration)
        io_stream.feed("late")
        io_stream.close()

    feed_thread = threading.Thread(target=feeder)
    spin_thread = threading.Thread(target=lambda: results.append(_spin(duration)))
    feed_thread.start()
    spin_thread.start()
    chunks = list(io_stream.stream(timeout=5))
    spin_thread.join()
    feed_thread.join()

    ratio = results[0] / baseline
    logger.info("spin throughput during stream(): %.0f%% of baseline", 100 * ratio)
    assert chunks == ["late"]
    # Lenient threshold: timing on shared CI machines is noisy. About 55% when the GIL is held while waiting.
    assert ratio >= 0.8, f"other threads only got {100 * ratio:.0f}% of their normal throughput"


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    sys.exit(pytest.main([__file__, "-v"]))
