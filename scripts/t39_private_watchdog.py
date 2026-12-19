"""Independent cleanup for one reviewed private T39 registry proof."""

from dataclasses import replace
from datetime import timedelta
import os
import re

from t39_relay_watchdog import Run as RelayRun, run_watchdog, validate


class Run(RelayRun):
    @classmethod
    def new(cls, run_id, started, watch_id, watch_at, *,
            cleanup_after=timedelta(minutes=75), expire_after=timedelta(hours=2)):
        if not re.fullmatch("[a-z0-9]{8,12}", run_id):
            raise ValueError("invalid private proof run ID")
        r = super().new(run_id, started, watch_id, watch_at,
                        cleanup_after=cleanup_after, expire_after=expire_after)
        return replace(r, stack="fdrt39p-" + run_id, resource_group="fdrt39p-" + run_id + "-proof")

    def verify_stack(self, stack):
        expected = (f"/subscriptions/{self.subscription}/resourceGroups/{self.resource_group}"
                    f"/providers/Microsoft.Resources/deploymentStacks/{self.stack}")
        tags = stack.get("tags") or {}
        if (stack.get("id", "").casefold() != expected.casefold()
                or tags.get("smokeRun") != self.run_id
                or tags.get("purpose") != "foundry-rag-t39-private-publish-proof"
                or tags.get("expiresUtc") != self.expires):
            raise ValueError("wrong private proof stack")


def items(run):
    prefix = f"/subscriptions/{run.subscription}/resourceGroups/{run.resource_group}/providers/"
    name = run.stack
    relay = "Microsoft.Relay/namespaces/" + name
    acr = "Microsoft.ContainerRegistry/registries/fdrt39p" + run.run_id
    zone = "Microsoft.Network/privateDnsZones/privatelink.azurecr.io"
    endpoint = "Microsoft.Network/privateEndpoints/" + name + "-registry"
    fixed = {
        acr: "2025-11-01",
        endpoint: "2024-05-01",
        endpoint + "/privateDnsZoneGroups/default": "2024-05-01",
        zone: "2020-06-01",
        zone + "/virtualNetworkLinks/" + name: "2020-06-01",
        "Microsoft.ManagedIdentity/userAssignedIdentities/" + name + "-writer": "2023-01-31",
        "Microsoft.ManagedIdentity/userAssignedIdentities/" + name + "-reader": "2023-01-31",
        "Microsoft.Network/virtualNetworks/" + name: "2024-05-01",
        "Microsoft.App/managedEnvironments/" + name: "2025-01-01",
        "Microsoft.App/jobs/" + name + "-publish": "2025-01-01",
        "Microsoft.App/jobs/" + name + "-readback": "2025-01-01",
        relay: "2024-01-01",
        relay + "/hybridConnections/release": "2024-01-01",
    }
    scopes = [prefix + base + "/providers/Microsoft.Authorization/roleAssignments/"
              for base in [acr, relay + "/hybridConnections/release"]]
    return {prefix + k: v for k, v in fixed.items()}, scopes


def check_inventory(manifest, expected_hash):
    run = validate(manifest, expected_hash, run_type=Run)
    fixed, scopes = items(run)
    remaining = {k.casefold(): v for k, v in fixed.items()}
    exact = {scope.casefold(): 0 for scope in scopes}
    for row in manifest["resources"]:
        key = row["id"].casefold()
        version = row["apiVersion"]
        scope = next((p for p in exact if key.startswith(p)), None)
        if scope is None:
            if remaining.pop(key, None) != version:
                raise ValueError("unreviewed private proof resource")
        elif version == "2022-04-01" and re.fullmatch(
                "[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", key.removeprefix(scope)):
            exact[scope] += 1
        else:
            raise ValueError("unreviewed private proof role assignment")
    if remaining or any(v != 2 for v in exact.values()):
        raise ValueError("incomplete private proof scope")
    return run


if __name__ == "__main__":
    if os.environ.get("T39_RELAY_ARM_ENABLED") != "reviewed-private-proof":
        raise ValueError("private proof cleanup is disabled")
    run_watchdog(check_inventory, Run, preflight=timedelta(minutes=5))
