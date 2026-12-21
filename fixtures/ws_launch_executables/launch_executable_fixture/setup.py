from setuptools import setup

package_name = "launch_executable_fixture"

setup(
    name=package_name,
    version="0.1.0",
    packages=[package_name],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/" + package_name]),
        ("share/" + package_name, ["package.xml"]),
        (
            "share/" + package_name + "/launch",
            ["launch/available.launch.py", "launch/missing.launch.py"],
        ),
    ],
    entry_points={
        "console_scripts": ["installed = launch_executable_fixture.command:main"],
    },
)
