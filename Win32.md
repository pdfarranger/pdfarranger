# PDF Arranger on Windows

## Prerequisites

Install [MSYS2](http://www.msys2.org). Once installed start the `MSYS2 UCRT64` shell (not the
`MSYS2 MSYS` or `MSYS2 MINGW64` shell), so that the UCRT64 tools are in the `PATH`.
Update all packages: 

```
pacman -Syu
```

You might need to run it again (it tells you to):

```
pacman -Su
```

Install the required dependencies:

```
pacman -S mingw-w64-ucrt-x86_64-gtk4 mingw-w64-ucrt-x86_64-python-gobject \
 mingw-w64-ucrt-x86_64-python-cairo mingw-w64-ucrt-x86_64-poppler \
 mingw-w64-ucrt-x86_64-python-lxml mingw-w64-ucrt-x86_64-qpdf mingw-w64-ucrt-x86_64-pybind11 \
 mingw-w64-ucrt-x86_64-gettext mingw-w64-ucrt-x86_64-gnutls mingw-w64-ucrt-x86_64-python-pillow \
 mingw-w64-ucrt-x86_64-python-dateutil mingw-w64-ucrt-x86_64-python-pip mingw-w64-ucrt-x86_64-libadwaita \
 mingw-w64-ucrt-x86_64-python-setuptools mingw-w64-ucrt-x86_64-python-cx-freeze git python-pip \
 mingw-w64-ucrt-x86_64-python-pikepdf mingw-w64-ucrt-x86_64-img2pdf
```

## Building PDF Arranger

Get the PDF Arranger sources:

```
git clone https://github.com/pdfarranger/pdfarranger.git
```

Then

```
cd pdfarranger
/ucrt64/bin/python3.exe ./setup.py build
/ucrt64/bin/python3.exe setup_win32.py bdist_msi
/ucrt64/bin/python3.exe setup_win32.py bdist_zip
```

## Debug / hacking

After running `setup.py build` it's possible to run PDF Arranger without creating the installer:

```
cd pdfarranger
/ucrt64/bin/python3.exe ./setup.py build
/ucrt64/bin/python3.exe -m pdfarranger
```

## Wine

> **Note:** this section and the Docker / Podman section below are outdated. They describe the
> GTK 3 build with the MINGW64 environment and the `wine-mingw64` image, which only provides
> GTK 3. PDF Arranger now needs GTK 4 and libadwaita from the UCRT64 environment, so these
> instructions do not work anymore until the container image is updated. Use the native
> Windows build described above (as done by the `build-win32` job of
> `.github/workflows/install.yml`).

MSYS2 no longer work in Wine (see <https://github.com/msys2/MSYS2-packages/issues/682>). To
create a pdfarranger installer in Wine you must first install the required mingw-w64 packages
on a real Windows box. Then copy the MSYS2 `/mingw64` to Linux and run installation process with
`wine /path/to/mingw64/bin/python3` instead of `/mingw64/bin/python3`.

To run the PDF Arranger in Wine you may have to:

```
unset $(env |grep ^XDG_ | cut -d= -f1)
```

## Docker / Podman

```bash
#! /bin/sh -ex

mydocker() {
  # You may switch to docker and adapt image name & tag if needed
  podman run -v local:/root/.wine/drive_c/users/root/.local \
    -v $PWD:/pdfarranger -w /pdfarranger -it docker.io/jeromerobert/wine-mingw64:1.8.1 "$@"
}

pythonwin32() {
  mydocker wine cmd /c z:/mingw64/bin/python "$@"
}

mydocker ./setup.py build
pythonwin32 setup_win32.py bdist_msi
pythonwin32 setup_win32.py bdist_zip
```
