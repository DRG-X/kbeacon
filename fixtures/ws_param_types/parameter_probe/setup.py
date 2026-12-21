"""Build the isolated ROS parameter fixture."""

from setuptools import setup

setup(
    name="parameter_probe",
    version="0.1.0",
    license="Apache-2.0",
    packages=["parameter_probe"],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/parameter_probe"]),
        ("share/parameter_probe", ["package.xml"]),
        ("share/parameter_probe/config", ["config/fault.yaml", "config/healthy.yaml"]),
    ],
    entry_points={"console_scripts": ["parameter_probe = parameter_probe.probe:main"]},
)
