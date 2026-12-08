from setuptools import setup, find_packages

with open("README.md", "r", encoding="utf-8") as fh:
    long_description = fh.read()

setup(
    name="nexrade-req",
    version="1.0.5",
    author="Vuong Phu",
    author_email="vuongphudev@gmail.com",
    description="Fast HTTP client for trading bots — rate-limit bypass via Nexrade relay nodes",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/nexrade/nexrade-req",
    license="MIT",
    packages=find_packages(),
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: MIT License",
        "Operating System :: OS Independent",
        "Programming Language :: Python :: 3",
        "Programming Language :: Python :: 3.9",
        "Programming Language :: Python :: 3.10",
        "Programming Language :: Python :: 3.11",
        "Programming Language :: Python :: 3.12",
        "Programming Language :: Python :: 3.13",
        "Topic :: Internet :: WWW/HTTP",
        "Topic :: Office/Business :: Financial",
    ],
    python_requires=">=3.9",
    install_requires=[
        "pyureq>=0.1.4",
    ],
    extras_require={
        "dev": [
            "pytest>=6.2.3",
            "pytest-cov>=2.11.1",
            "flake8>=3.9.0",
        ],
    },
)
