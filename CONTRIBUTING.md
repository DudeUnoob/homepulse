# Contributing

Run these checks from the repository root on Linux with Python 3.11 or newer.

```sh
python3 -m unittest discover -s tests
python3 tests/simulate_storage.py
```

Keep runtime code in the Python standard library. Use plain HTML, CSS, and JavaScript with local assets. Keep installation free of package downloads and builds.

For collector or storage changes, check 60 seconds idle and 60 seconds with one dashboard open. Aim for less than 1% of a core and 60 MB of systemd memory in both runs. Keep the unit caps and the three-disk simulation below 1 MB. Test schema changes against a copy of an older database.

For dashboard changes, check light and dark modes at phone and desktop widths. Remove private machine details from any shared output.
