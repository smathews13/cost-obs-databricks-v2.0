"""Cloud display names and instance-family grouping for cluster views.

This module deliberately holds no VM or hourly prices. Billed DBUs are not VM
node-hours, so cloud infrastructure cost is never derived from DBUs; it comes
only from a connected cloud billing integration (P0-02).
"""
from __future__ import annotations


def get_instance_family(instance_type: str | None, cloud: str) -> str:
    """Extract the instance family from an instance type.

    Args:
        instance_type: The instance type string
        cloud: The cloud provider

    Returns:
        The instance family (e.g., "m5" for AWS, "D" for Azure)
    """
    if not instance_type:
        return "unknown"

    cloud_upper = cloud.upper() if cloud else ""

    if cloud_upper == "AZURE":
        # Azure format: Standard_<Family><Size>_v<version>
        # Examples: Standard_D8s_v3, Standard_E16ds_v4, Standard_NC6s_v3
        if instance_type.startswith("Standard_"):
            # Extract family letter(s) after "Standard_"
            family_part = instance_type[9:]  # Remove "Standard_"
            # Get the letter(s) before the first digit
            family = ""
            for char in family_part:
                if char.isdigit():
                    break
                family += char
            # Return with "Standard_" prefix to match frontend expectations
            return f"Standard_{family}" if family else "unknown"
        return "unknown"
    elif cloud_upper == "GCP":
        # GCP format: <family>-<type>-<size>
        # Examples: n2-standard-4, e2-highmem-8, c2-standard-16, a2-highgpu-1g
        parts = instance_type.split("-")
        return parts[0] if parts else "unknown"
    else:
        # AWS format: <family>.<size>
        # Examples: m5.xlarge, i3.2xlarge, g4dn.xlarge
        parts = instance_type.split(".")
        if parts and parts[0]:
            return parts[0]
        return "unknown"


def get_cloud_display_name(cloud: str) -> str:
    """Get a display-friendly name for the cloud provider."""
    cloud_upper = cloud.upper() if cloud else ""

    if cloud_upper == "AWS":
        return "AWS"
    elif cloud_upper == "AZURE":
        return "Azure"
    elif cloud_upper == "GCP":
        return "GCP"
    else:
        return "Cloud"
