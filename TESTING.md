# Testing

The code is tested using [unittest](https://docs.python.org/3/library/unittest.html). Currently there are 3 files:
1. `test.py` which test the GUI with `gtkdriver.py`, a small GTK 4 test driver with a
   [dogtail](https://gitlab.com/dogtail/dogtail) like API. It requires a X11 server (Xvfb is
   started if `DISPLAY` is not set) and [python-xlib](https://github.com/python-xlib/python-xlib)
2. `test_core.py` which test Page and LayerPage class
3. `test_exporter.py` which test that exported pdf is as expected

When a PR is made a test is automatically run. If the test fail it (should be) because the PR introduce a new bug, or because the behavior of the app is changed and the tests are not updated to reflect the change.

The tests can be run locally using the examples below.

Some more info is found in beginning of test.py

## Run tests locally (with visible GUI)

```sh
# Make folder tests/ as a package
touch tests/__init__.py
# Run whole GUI test
python3 -X tracemalloc -u -m unittest -v -f tests.test
# Run only TestBatch05 (batches can be run alone, the test names are zero-padded)
python3 -X tracemalloc -u -m unittest -v -f tests.test.TestBatch05
# Run test_core
python3 -X tracemalloc -u -m unittest -v -f tests.test_core
# Run test_exporter
python3 -X tracemalloc -u -m unittest -v -f tests.test_exporter
```

## Run tests in Docker (GUI not visible)

```sh
# Run all tests in test.py
docker run -w /src -v $PWD:/src jeromerobert/pdfarranger-docker-ci:1.5.0 sh -c "pip install .[image] ; python3 -X tracemalloc -u -m unittest tests.test"
# Run all tests (test.py, test_core.py, test_exporter.py) and coverage
docker run -w /src -v $PWD:/src jeromerobert/pdfarranger-docker-ci:1.5.0 sh -c "pip install .[image] ; python3 -X tracemalloc -u -m unittest discover -s tests -v -f ; python3 -m coverage combine ; python3 -m coverage html"
```
