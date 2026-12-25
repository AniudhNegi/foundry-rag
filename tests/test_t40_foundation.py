"""Check the compiled, default-off T40 staging foundation with no Azure calls."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest


class TestT40Foundation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bicep = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(bicep).is_file():
            raise unittest.SkipTest("standalone Bicep is not installed")
        root = Path(__file__).resolve().parents[1]
        cls.template = json.loads(
            subprocess.check_output([
                bicep, "build", str(root / "infra/t40-staging/foundation.bicep"), "--stdout",
            ])
        )

    def modules(self):
        result = {}
        for node in self.template["resources"]:
            self.assertEqual(node["type"], "Microsoft.Resources/deployments")
            self.assertEqual(node["condition"], "[parameters('deployApproved')]")
            _, role = node["name"].split("fdrt40-")
            result[role.split("-")[0]] = node
        self.assertEqual(set(result), {"data", "registry", "messaging"})
        return result

    def resource(self, module, resource_type):
        matches = [
            r for r in module["properties"]["template"]["resources"]
            if r["type"] == resource_type
        ]
        self.assertEqual(len(matches), 1, resource_type)
        return matches[0]

    def test_foundation_is_off_by_default_and_orders_dependents(self):
        self.assertIs(self.template["parameters"]["deployApproved"]["defaultValue"], False)
        modules = self.modules()
        for role, node in modules.items():
            self.assertIs(node["properties"]["parameters"]["stagingSmoke"]["value"], True)
            edges = node.get("dependsOn", [])
            if role == "data":
                self.assertEqual(edges, [])
            else:
                self.assertEqual(len(edges), 1)
                self.assertIn("fdrt40-data-", edges[0])
        worker = modules["messaging"]["properties"]["parameters"]["workerIdentityId"]["value"]
        self.assertIn("fdrt40-data-", worker)
        self.assertIn(".outputs.workerIdentityId.value", worker)

    def test_private_registry_and_single_capacity_message_bus(self):
        modules = self.modules()
        reg = self.resource(modules["registry"], "Microsoft.ContainerRegistry/registries")
        self.assertEqual(reg["sku"]["name"], "Premium")
        properties = reg["properties"]
        self.assertEqual(properties["publicNetworkAccess"], "Disabled")
        self.assertEqual(properties["networkRuleBypassOptions"], "None")
        self.assertFalse(properties["adminUserEnabled"])
        self.assertFalse(properties["anonymousPullEnabled"])
        self.assertEqual(properties["roleAssignmentMode"], "AbacRepositoryPermissions")
        bus = self.resource(modules["messaging"], "Microsoft.ServiceBus/namespaces")
        self.assertEqual(bus["sku"]["capacity"], 1)
        self.assertTrue(bus["properties"]["disableLocalAuth"])
        events = self.resource(
            modules["messaging"], "Microsoft.EventGrid/systemTopics/eventSubscriptions",
        )
        self.assertEqual(events["condition"], "[not(parameters('stagingSmoke'))]")
        queues = self.resource(
            modules["messaging"], "Microsoft.ServiceBus/namespaces/queues",
        )
        self.assertIn("blob-ingest", queues["name"])
        self.assertTrue(queues["properties"]["requiresDuplicateDetection"])
        self.assertEqual(queues["properties"]["requiresSession"], "[parameters('stagingSmoke')]")


class TestT40Runtime(unittest.TestCase):
    def test_no_public_ingress_tag_pull_or_second_queue_consumer(self):
        bicep = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(bicep).is_file():
            self.skipTest("standalone Bicep is not installed")
        root = Path(__file__).resolve().parents[1]
        template = json.loads(subprocess.check_output([
            bicep, "build", str(root / "infra/t40-staging/runtime.bicep"), "--stdout",
        ]))
        params = template["parameters"]
        self.assertFalse(params["deployApproved"]["defaultValue"])
        self.assertFalse(params["privateImagesVerified"]["defaultValue"])
        self.assertEqual(params["privateBlobFormats"]["defaultValue"], "pdf")
        self.assertFalse(params["privateProvidersVerified"]["defaultValue"])
        self.assertFalse(params["stagingAccessVerified"]["defaultValue"])
        self.assertEqual(params["privateBlobFormats"]["allowedValues"], ["pdf", "pdf,txt", "pdf,txt,wav", "pdf,txt,wav,png", "pdf,txt,wav,png,mp4"])
        self.assertEqual(params["rerankerToken"]["type"], "securestring")
        self.assertEqual(len(template["resources"]), 3)
        for node in template["resources"]:
            self.assertEqual(node["condition"], "[variables('startable')]")
            prop = node["properties"]
            self.assertEqual(prop["configuration"]["registries"], "[variables('imagePull')]")
            pull = template["variables"]["imagePull"]
            self.assertEqual(len(pull), 1)
            self.assertEqual(pull[0]["identity"], "[resourceId('Microsoft.ManagedIdentity/userAssignedIdentities', variables('names').readerIdentity)]")
            container = prop["template"]["containers"][0]
            image = container["image"]
            self.assertIn("variables('imageHost')", image)
            self.assertIn("@{1}", image)
            self.assertNotIn("ghcr.io", image)
            settings = json.dumps(container["env"])
            self.assertNotIn("FOUNDRY_SERVICEBUS_NAMESPACE", settings)
            if node["type"] == "Microsoft.App/jobs":
                cfg = prop["configuration"]
                self.assertEqual(cfg["triggerType"], "Manual")
                self.assertEqual(cfg["replicaRetryLimit"], 0)
                self.assertEqual(container["command"], ["python3", "-c"])
                self.assertIn("'SMOKE_STAGE', 'value', 't40'", settings)
            else:
                self.assertEqual(node["type"], "Microsoft.App/containerApps")
                ingress = prop["configuration"]["ingress"]
                self.assertFalse(ingress["external"])
                self.assertFalse(ingress["allowInsecure"])
                self.assertEqual(prop["template"]["scale"]["maxReplicas"], 1)
                self.assertIn("FOUNDRY_RERANK_TOKEN", settings)
                self.assertIn("secretRef", settings)


class TestT40EventActivation(unittest.TestCase):
    def test_activation_is_guarded_and_uses_one_static_session(self):
        bicep = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(bicep).is_file():
            self.skipTest("standalone Bicep is not installed")
        root = Path(__file__).resolve().parents[1]
        template = json.loads(subprocess.check_output([
            bicep, "build", str(root / "infra/t40-staging/activate-events.bicep"), "--stdout",
        ]))
        self.assertFalse(template["parameters"]["deployApproved"]["defaultValue"])
        self.assertFalse(template["parameters"]["soleConsumerVerified"]["defaultValue"])
        node, = template["resources"]
        self.assertEqual(node["condition"], "[and(parameters('deployApproved'), parameters('soleConsumerVerified'))]")
        p = node["properties"]
        self.assertEqual(p["filter"]["includedEventTypes"], ["Microsoft.Storage.BlobCreated"])
        self.assertTrue(p["filter"]["subjectBeginsWith"].endswith("/inputs/blobs/synthetic-t22/"))
        via = p["deliveryWithResourceIdentity"]
        self.assertEqual(via["identity"]["type"], "SystemAssigned")
        self.assertEqual(via["destination"]["endpointType"], "ServiceBusQueue")
        mapping, = via["destination"]["properties"]["deliveryAttributeMappings"]
        self.assertEqual((mapping["name"], mapping["type"]), ("SessionId", "Static"))
        self.assertIn("t40-synthetic-", mapping["properties"]["value"])

    def test_worker_binding_only_uses_sessions_when_staging_enabled(self):
        root = Path(__file__).resolve().parents[1]
        program = (
            "import json, sys;"
            "from pathlib import Path;"
            "root=Path(sys.argv[1]);"
            "sys.path[:0]=[str(root/'infra/t23-worker'),str(root/'src')];"
            "import function_app;"
            "f=next(f for f in function_app.app.get_functions() if f.get_function_name()=='t23_queue');"
            "print(f.get_function_json())"
        )
        for switch, expected in (("0", False), ("1", True)):
            body = json.loads(subprocess.check_output(
                [sys.executable, "-c", program, str(root)],
                env={**os.environ, "FOUNDRY_T40_QUEUE_SESSIONS": switch},
            ))
            trigger = next(b for b in body["bindings"] if b["type"] == "serviceBusTrigger")
            self.assertEqual(trigger["queueName"], "blob-ingest")
            self.assertIs(trigger["isSessionsEnabled"], expected)


class TestT40FunctionResources(unittest.TestCase):
    def test_host_storage_and_function_are_keyless_private_and_disabled(self):
        bicep = shutil.which("bicep") or str(Path.home() / ".azure/bin/bicep")
        if not Path(bicep).is_file():
            self.skipTest("standalone Bicep is not installed")
        root = Path(__file__).resolve().parents[1]

        def compile_stage(file):
            t = json.loads(subprocess.check_output([
                bicep, "build", str(root / "infra/t40-staging" / file), "--stdout",
            ]))
            self.assertFalse(t["parameters"]["deployApproved"]["defaultValue"])
            return t

        t = compile_stage("function-storage.bicep")
        self.assertEqual(t["variables"]["services"], ["blob", "queue", "table"])
        storage = next(x for x in t["resources"] if x["type"] == "Microsoft.Storage/storageAccounts")
        self.assertFalse(storage["properties"]["allowSharedKeyAccess"])
        self.assertEqual(storage["properties"]["publicNetworkAccess"], "Disabled")
        self.assertNotIn("listKeys", json.dumps(t))
        dns_group = next(x for x in t["resources"] if x["type"].endswith("/privateDnsZoneGroups"))
        dependencies = dns_group["dependsOn"]
        self.assertIn("zones", dependencies)
        self.assertNotIn("sub(copyIndex()", json.dumps(dns_group))
        zone_id = dns_group["properties"]["privateDnsZoneConfigs"][0]["properties"]["privateDnsZoneId"]
        self.assertIn("resourceId('Microsoft.Network/privateDnsZones'", zone_id)
        self.assertIn("variables('services')[copyIndex()]", zone_id)
        t = compile_stage("functions.bicep")
        self.assertEqual(t["parameters"]["privateBlobFormats"]["defaultValue"], "pdf")
        self.assertFalse(t["parameters"]["privateProvidersVerified"]["defaultValue"])
        self.assertFalse(t["parameters"]["stagingAccessVerified"]["defaultValue"])
        self.assertEqual(t["parameters"]["privateBlobFormats"]["allowedValues"], ["pdf", "pdf,txt", "pdf,txt,wav", "pdf,txt,wav,png", "pdf,txt,wav,png,mp4"])
        self.assertIn("equals(parameters('videoIndexerProviderVersion'), 'arm-2025-04-01')", t["variables"]["mediaReady"])
        app = next(x for x in t["resources"] if x["type"] == "Microsoft.Web/sites")
        p = app["properties"]
        self.assertEqual(p["publicNetworkAccess"], "Disabled")
        self.assertTrue(p["httpsOnly"])
        self.assertIn("/subnets/functions", p["virtualNetworkSubnetId"])
        fc = p["functionAppConfig"]
        self.assertEqual(fc["runtime"], {"name": "python", "version": "3.12"})
        self.assertNotIn("alwaysReady", fc["scaleAndConcurrency"])
        self.assertEqual(fc["deployment"]["storage"]["authentication"]["type"], "UserAssignedIdentity")
        app_settings = p["siteConfig"]["appSettings"]
        # Compiled concat starts with the unconditional app settings. All five
        # PDF/text/media profiles must receive the identical keyless host URIs.
        common_settings = app_settings.split("if(contains(parameters('privateBlobFormats'), 'wav')", 1)[0]
        self.assertNotEqual(common_settings, app_settings)
        self.assertEqual(t["variables"]["hostStorage"], "[variables('names').functionStorage]")
        self.assertEqual(t["variables"]["suffix"], "[environment().suffixes.storage]")
        for service in ("blob", "queue", "table"):
            name = f"AzureWebJobsStorage__{service}ServiceUri"
            exact = (f"createObject('name', '{name}', 'value', "
                     f"format('https://{{0}}.{service}.{{1}}', variables('hostStorage'), variables('suffix')))")
            self.assertIn(exact, common_settings)
            self.assertEqual(app_settings.count(name), 1)
        self.assertIn("createObject('name', 'AzureWebJobsStorage__accountName', 'value', variables('hostStorage'))", common_settings)
        self.assertIn("createObject('name', 'AzureWebJobsStorage__credential', 'value', 'managedidentity')", common_settings)
        self.assertIn("AzureWebJobsStorage__clientId", common_settings)
        self.assertNotIn("createObject('name', 'AzureWebJobsStorage',", app_settings)
        self.assertNotIn("listKeys", json.dumps(t))
        plan = next(x for x in t["resources"] if x["type"] == "Microsoft.Web/serverfarms")
        self.assertEqual(plan["sku"], {"name": "FC1", "tier": "FlexConsumption"})
        settings = json.dumps(app_settings)
        self.assertIn("FOUNDRY_T40_QUEUE_SESSIONS", settings)
        self.assertIn("FOUNDRY_T41_PRIVATE_BLOB_FORMATS", settings)
        self.assertIn("synthetic-t41-text-v1", json.dumps(t["variables"]))
        self.assertIn("synthetic-t41-media-v1", json.dumps(t["variables"]))
        self.assertIn("FoundryServiceBus__fullyQualifiedNamespace", settings)
        self.assertIn("FOUNDRY_ANSWER_DEPLOYMENT", settings)
        creds = [x for x in t["resources"] if x["type"].endswith("/basicPublishingCredentialsPolicies")]
        self.assertEqual(len(creds), 2)
        self.assertTrue(all(not x["properties"]["allow"] for x in creds))

        endpoint = next(x for x in t["resources"] if x["type"] == "Microsoft.Network/privateEndpoints")
        self.assertIn("/subnets/private-services", endpoint["properties"]["subnet"]["id"])
        self.assertEqual(endpoint["properties"]["privateLinkServiceConnections"][0]["properties"]["groupIds"], ["sites"])
        role = next(x for x in t["resources"] if x["type"] == "Microsoft.Authorization/roleDefinitions")
        self.assertEqual(role["properties"]["assignableScopes"], ["[resourceGroup().id]"])
        self.assertEqual(role["properties"]["permissions"][0]["actions"], ["Microsoft.Web/sites/publish/action"])
        assignment = next(x for x in t["resources"] if x["type"] == "Microsoft.Authorization/roleAssignments")
        self.assertEqual(assignment["scope"], "[resourceId('Microsoft.Web/sites', variables('names').functionApp)]")
        self.assertEqual(assignment["name"], "[guid(resourceId('Microsoft.Web/sites', variables('names').functionApp), resourceId('Microsoft.ManagedIdentity/userAssignedIdentities', variables('names').writerIdentity), 't40-scm-submit')]")
        self.assertEqual(assignment["properties"]["principalId"], "[reference(resourceId('Microsoft.ManagedIdentity/userAssignedIdentities', variables('names').writerIdentity), '2023-01-31').principalId]")


if __name__ == "__main__":
    unittest.main()
