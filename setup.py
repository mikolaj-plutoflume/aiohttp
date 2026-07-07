import os
import pathlib
import shutil
import subprocess
import sys

from setuptools import Extension, setup
from setuptools.command.build_ext import build_ext

if sys.version_info < (3, 10):
    raise RuntimeError("aiohttp 3.x requires Python 3.10+")


USE_SYSTEM_DEPS = bool(
    os.environ.get("AIOHTTP_USE_SYSTEM_DEPS", os.environ.get("USE_SYSTEM_DEPS"))
)
NO_EXTENSIONS: bool = bool(os.environ.get("AIOHTTP_NO_EXTENSIONS"))
CYTHON_TRACING: bool = bool(os.environ.get("AIOHTTP_CYTHON_TRACE"))
HERE = pathlib.Path(__file__).parent
IS_GIT_REPO = (HERE / ".git").exists()


if sys.implementation.name != "cpython":
    NO_EXTENSIONS = True


if (
    not USE_SYSTEM_DEPS
    and IS_GIT_REPO
    and not (HERE / "vendor/llhttp/README.md").exists()
):
    print("Install submodules when building from git clone", file=sys.stderr)
    print("Hint:", file=sys.stderr)
    print("  git submodule update --init", file=sys.stderr)
    sys.exit(2)


def _generate_sources_from_git_checkout() -> None:
    """Run the codegen steps the release process normally bakes into the sdist.

    Released sdists ship pre-generated `.c`/llhttp build files (produced by
    `make cythonize` / `make generate-llhttp`), so pip never needs to build
    them. A plain git checkout has neither (both are gitignored), so a source
    build has to generate them here instead.
    """
    find_header_c = HERE / "aiohttp/_find_header.c"
    if not find_header_c.exists():
        subprocess.run(
            [sys.executable, str(HERE / "tools/gen.py")], cwd=HERE, check=True
        )

    from Cython.Build import cythonize

    pyx_sources = [
        "aiohttp/_http_parser.pyx",
        "aiohttp/_http_writer.pyx",
        "aiohttp/_websocket/mask.pyx",
    ]
    to_cythonize = [
        src for src in pyx_sources if not (HERE / src).with_suffix(".c").exists()
    ]
    reader_c = HERE / "aiohttp/_websocket/reader_c.c"
    if not reader_c.exists():
        to_cythonize.append("aiohttp/_websocket/reader_c.py")
    if to_cythonize:
        cythonize(
            to_cythonize,
            language_level=3,
            include_path=["aiohttp"],
            compiler_directives={"freethreading_compatible": True},
        )

    llhttp_header = HERE / "vendor/llhttp/build/llhttp.h"
    if not USE_SYSTEM_DEPS and not llhttp_header.exists():
        if not (shutil.which("node") and shutil.which("npm")):
            print(
                "Building aiohttp from a git checkout needs Node.js/npm to "
                "generate vendor/llhttp/build (see vendor/llhttp's package.json).",
                file=sys.stderr,
            )
            sys.exit(2)
        llhttp_dir = HERE / "vendor/llhttp"
        subprocess.run(["npm", "ci"], cwd=llhttp_dir, check=True)
        subprocess.run(
            ["node", "--import", "tsx", "bin/generate.ts"], cwd=llhttp_dir, check=True
        )


if not NO_EXTENSIONS and IS_GIT_REPO:
    _generate_sources_from_git_checkout()


# NOTE: makefile cythonizes all Cython modules

if USE_SYSTEM_DEPS:
    import shlex

    import pkgconfig

    llhttp_sources = []
    llhttp_kwargs = {
        "extra_compile_args": shlex.split(pkgconfig.cflags("libllhttp")),
        "extra_link_args": shlex.split(pkgconfig.libs("libllhttp")),
    }
else:
    llhttp_sources = [
        "vendor/llhttp/build/c/llhttp.c",
        "vendor/llhttp/src/native/api.c",
        "vendor/llhttp/src/native/http.c",
    ]
    llhttp_kwargs = {
        "define_macros": [("LLHTTP_STRICT_MODE", 0)],
        "include_dirs": ["vendor/llhttp/build"],
    }

cython_trace_macros = [("CYTHON_TRACE", 1)] if CYTHON_TRACING else []
if cython_trace_macros:
    llhttp_kwargs.setdefault("define_macros", []).extend(cython_trace_macros)

extensions = [
    Extension(
        "aiohttp._websocket.mask",
        ["aiohttp/_websocket/mask.c"],
        define_macros=cython_trace_macros,
    ),
    Extension(
        "aiohttp._http_parser",
        [
            "aiohttp/_http_parser.c",
            "aiohttp/_find_header.c",
            *llhttp_sources,
        ],
        **llhttp_kwargs,
    ),
    Extension(
        "aiohttp._http_writer",
        ["aiohttp/_http_writer.c"],
        define_macros=cython_trace_macros,
    ),
    Extension(
        "aiohttp._websocket.reader_c",
        ["aiohttp/_websocket/reader_c.c"],
        define_macros=cython_trace_macros,
    ),
]


class ParallelBuildExt(build_ext):
    def build_extensions(self) -> None:
        if self.parallel is None:
            self.parallel = os.cpu_count() or 1
        super().build_extensions()


build_type = "Pure" if NO_EXTENSIONS else "Accelerated"
setup_kwargs = (
    {}
    if NO_EXTENSIONS
    else {"ext_modules": extensions, "cmdclass": {"build_ext": ParallelBuildExt}}
)

print("*********************", file=sys.stderr)
print("* {build_type} build *".format_map(locals()), file=sys.stderr)
print("*********************", file=sys.stderr)
setup(**setup_kwargs)
