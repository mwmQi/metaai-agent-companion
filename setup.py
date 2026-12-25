from setuptools import find_packages, setup

setup(
    name="metaaichat",
    version="1.0.0",
    description="Meta AI web chat CLI and OpenAI-compatible router for agents",
    python_requires=">=3.10",
    packages=find_packages(),
    install_requires=["click>=8.0", "requests>=2.28", "websockets>=12"],
    entry_points={
        "console_scripts": [
            "metaaichat=metaaichat.cli:main",
            "metaaichat-router=metaaichat.router:main",
        ]
    },
    license="Apache-2.0",
)
