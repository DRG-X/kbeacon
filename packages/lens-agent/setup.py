from setuptools import setup

setup(
    name="lens_agent",
    version="0.1.0",
    license="Apache-2.0",
    packages=["lens_agent"],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/lens_agent"]),
        ("share/lens_agent", ["package.xml", "LICENSE", "NOTICE"]),
    ],
    install_requires=["setuptools", "lens-core"],
    entry_points={
        "console_scripts": [
            "snapshot = lens_agent.snapshot:main",
            "live = lens_agent.live:main",
        ]
    },
)
