"""Offline regression check for the T39 ARM identity dependency graph."""
import json
import sys


def verify(template):
    def require(condition, explanation):
        if not condition:
            raise ValueError(explanation)

    require(template["parameters"]["deployApproved"]["defaultValue"] is False,
            "live proof must default off")
    resources = template["resources"]
    deployment, = [r for r in resources if r["type"] == "Microsoft.Resources/deployments"]
    jobs, = [r for r in resources if r["type"] == "Microsoft.App/jobs"]
    listener, = [r for r in resources if r["type"] == "Microsoft.Authorization/roleAssignments"
                 and "'relay-listen'" in r["name"]]
    staging = "stagingSmoke" in template["parameters"]
    if staging:
        require(template["parameters"]["stagingSmoke"]["defaultValue"] is False,
                "staging mode may not become the T39 default")
    for r in resources:
        gate = "[parameters('deployApproved')]"
        if staging and r["type"] in ("Microsoft.Network/virtualNetworks", "Microsoft.Resources/deployments"):
            gate = "[and(parameters('deployApproved'), not(parameters('stagingSmoke')))]"
        require(r["condition"] == gate, "a parent Azure resource is not gated")
    module_id = "resourceId('Microsoft.Resources/deployments', format('{0}-registry', variables('name')))"
    for resource in (jobs, listener):
        require("[" + module_id + "]" in resource["dependsOn"],
                "identity consumer can run before the registry module")
        serialized_resource = json.dumps(resource)
        if staging:
            # T40's branch may use the identities from its already-deployed
            # foundation. Remove only complete, known lazy false/true branches
            # so the original T39 check still examines the default branch.
            writer = ("reference(resourceId('Microsoft.ManagedIdentity/userAssignedIdentities', "
                      "format('{0}-writer', variables('name'))), '2023-01-31')")
            reader = writer.replace("-writer", "-reader")
            staging_only = (
                writer + ".principalId",
                writer + ".clientId",
                f"if(equals(copyIndex(), 0), {writer}.clientId, {reader}.clientId)",
            )
            for value in staging_only:
                serialized_resource = serialized_resource.replace(f"if(parameters('stagingSmoke'), {value}, ", "")
        require("reference(resourceId('Microsoft.ManagedIdentity" not in serialized_resource,
                "identity property is looked up directly from the T39 parent")
    principal = listener["properties"]["principalId"]
    require(module_id in principal and ".outputs.publisherIdentity.value.principalId" in principal,
            "Relay listener must use the scoped writer's module output")
    require("variables('writerId'), 'relay-listen'" in listener["name"] and
            "reference(" not in listener["name"], "Relay role manifest ID must remain deterministic")

    nested = deployment["properties"]["template"]
    for index, name in enumerate(("publisherIdentity", "readbackIdentity")):
        identity = nested["outputs"][name]["value"]
        for field in ("clientId", "principalId"):
            require(f".{field}" in identity
                    and f"variables('repositoryRoles')[{index}]" in identity,
                    "child identity output does not point to its expected managed identity")
    identity_map, = jobs["identity"]["userAssignedIdentities"]
    require("if(equals(copyIndex(), 0), variables('writerId'), variables('readerId'))" in identity_map,
            "publish and readback must use distinct identity attachments")
    app = jobs["properties"]
    serialized = json.dumps(app["template"]["containers"])
    require(".outputs.publisherIdentity.value.clientId" in serialized and
            ".outputs.readbackIdentity.value.clientId" in serialized,
            "jobs must use the client IDs returned by the completed module")
    require(app["configuration"]["triggerType"] == "Manual"
            and app["configuration"]["replicaRetryLimit"] == 0,
            "proof jobs should not run automatically or retry")
    print("ARM dependency verified: registry identities precede scoped Relay and job use")


if __name__ == "__main__":
    verify(json.load(sys.stdin))
