#!/usr/bin/env python
# fmt: off

from pathlib import Path

import setuptools
from setuptools import setup

PWD = Path(__file__).parent


def setup():
    package_name = "paper_annotation"
    root = PWD.resolve()

    # Read in package meta from about.py
    about_path = root / package_name / "about.py"
    with about_path.open("r", encoding="utf8") as f:
        about = {}
        exec(f.read(), about)

    # Read in requirements, skipping blank lines and comments
    requirements_path = root / "requirements.in"
    with requirements_path.open("r", encoding="utf8") as f:
        lines = [line.strip() for line in f]
    requirements = [line for line in lines if line and not line.startswith("#")]

    setuptools.setup(
        name=package_name,
        description=about["__summary__"],
        author=about["__author__"],
        author_email=about["__email__"],
        url=about["__uri__"],
        version=about["__version__"],
        license=about["__license__"],
        packages=setuptools.find_packages(exclude=["tests"]),
        install_requires=requirements,
        zip_safe=True,
        entry_points={
            # Add the recipe modules under the `ellf_recipes` entry point to ensure
            # the recipe declarations can be imported and indexed.
            "ellf_recipes": [
                f"{package_name} = {package_name}.recipes"
            ],
        },
    )

if __name__ == "__main__":
    setup()
