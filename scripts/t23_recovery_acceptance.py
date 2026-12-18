"""Run the isolated T23 crash/retry probe with Core Tools and synthetic provider fixtures."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from azure.servicebus import ServiceBusClient, ServiceBusMessage

import t23_acceptance_fixture as fixture
from foundry_rag.durable_pdf_worker import queue_refs

REPO = Path(__file__).resolve().parents[1]
HOST = "http://127.0.0.1:17825"
DURABLE = HOST + "/runtime/webhooks/durabletask"


def wait_for(read, seconds=75):
    deadline = monotonic() + seconds
    while monotonic() < deadline:
        try:
            result = read()
            if result:
                return result
        except (URLError, TimeoutError):
            pass
        sleep(.5)
    raise TimeoutError("local acceptance phase timed out")


def http(url, payload=None):
    if payload is not None:
        request = Request(url, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    else:
        request = Request(url)
    with urlopen(request, timeout=4) as response:
        return response.status, json.load(response)


@contextmanager
def process(args, directory, name, env):
    path = directory / (name + ".log")
    with path.open("wb") as logs:
        job = subprocess.Popen(args, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                               stdout=logs, stderr=subprocess.STDOUT, start_new_session=True)
        try:
            yield job
        except BaseException:
            # Fixture contains only synthetic data. Avoid dumping connection strings.
            lines = path.read_text(errors="replace").splitlines()[-35:]
            print("\n".join(line for line in lines if "SharedAccessKey" not in line), file=sys.stderr)
            raise
        finally:
            if job.poll() is None:
                os.killpg(job.pid, signal.SIGTERM)
                try:
                    job.wait(timeout=6)
                except subprocess.TimeoutExpired:
                    os.killpg(job.pid, signal.SIGKILL)
                    job.wait(timeout=4)


def completed(instance):
    try:
        _, state = http(DURABLE + "/instances/" + instance)
    except HTTPError as exc:
        if exc.code == 404:
            return False
        raise
    status = state["runtimeStatus"]
    if status in ("Failed", "Terminated"):
        raise AssertionError("Orchestration did not recover: " + status)
    if status == "Completed":
        assert state["output"] == {"state": "ready"}, state["output"]
        return True
    return False


def drained(receiver):
    return not receiver.peek_messages(max_message_count=1)


def run(broker):
    connection = os.environ.get("T23_EMULATOR_CONNECTION", "")
    if broker and not (connection.startswith("Endpoint=sb://127.0.0.1;")
                       and "UseDevelopmentEmulator=true" in connection):
        raise ValueError("requires the loopback Service Bus emulator")
    with TemporaryDirectory(prefix="t23-synthetic-") as folder:
        directory = Path(folder)
        os.environ["T23_FIXTURE_ROOT"] = str(directory)
        fixture.setup()
        worker = REPO / "infra" / "t23-worker"
        shutil.copyfile(worker / "host.json", directory / "host.json")
        shutil.copyfile(worker / "function_app.py", directory / "candidate.py")
        (directory / "function_app.py").write_text(
            "import candidate\nimport t23_acceptance_fixture as fixture\n"
            "candidate.services = fixture.services\n"
            "candidate.private_pdf_processor = fixture.processor_factory\n"
            "original_registration = candidate.registrations\n"
            "def observed_registration(body):\n"
            "    result = original_registration(body)\n"
            "    fixture.record_delivery()\n"
            "    return result\n"
            "candidate.registrations = observed_registration\n"
            "app = candidate.app\n"
        )
        env = {**os.environ,
               "PYTHONPATH": os.pathsep.join(str(REPO / x) for x in ("src", "tests", "scripts")),
               "PYTHONDONTWRITEBYTECODE": "1",
               "FUNCTIONS_WORKER_RUNTIME": "python",
               "AZURE_FUNCTIONS_CORE_TOOLS_TELEMETRY_OPTOUT": "1",
               "AzureWebJobsStorage": "UseDevelopmentStorage=true"}
        args = ["func", "start", "--address", "127.0.0.1", "--port", "17825", "--timeout", "60"]
        if broker:
            env["FoundryServiceBus"] = connection
        else:
            env["AzureFunctionsJobHost__extensions__durableTask__localRpcEndpointEnabled"] = "false"
            env["AzureWebJobs.t23_queue.Disabled"] = "true"
            args += ["--functions", "t23_durable_pdf", "t23_publish_pdf"]

        payload = json.dumps(fixture.event()).encode()
        # Compute the expected instance without staging via the test's broker path.
        from foundry_rag.blob_ingress import source_id
        from foundry_rag.contracts import digest
        from foundry_rag.durable_pdf_worker import PdfJobRef
        source = source_id("fixture", fixture.NAME)
        ref = PdfJobRef(digest("source", fixture.TENANT, source),
                        digest(digest(fixture.TENANT, source, fixture.VERSION), "v1"))
        azurite_args = ["azurite", "--silent", "--location", str(directory / "storage"),
                        "--blobHost", "127.0.0.1", "--queueHost", "127.0.0.1",
                        "--tableHost", "127.0.0.1"]
        with process(azurite_args, directory, "azurite", env) as azurite:
            sleep(1)
            if azurite.poll() is not None:
                raise RuntimeError("isolated Azurite startup failed")
            with process(args, directory, "functions", env):
                wait_for(lambda: http(HOST + "/admin/host/status")[0] == 200)
                if broker:
                    with ServiceBusClient.from_connection_string(connection, retry_total=0) as bus:
                        with bus.get_queue_sender("blob-ingest") as send:
                            send.send_messages(ServiceBusMessage(payload, message_id="first"))
                            wait_for(lambda: completed(ref.instance))
                            send.send_messages(ServiceBusMessage(payload, message_id="redelivery"))
                        with bus.get_queue_receiver("blob-ingest", max_wait_time=4) as receive:
                            wait_for(lambda: fixture.delivered() == 2 and drained(receive), seconds=25)
                        sleep(3)
                else:
                    with fixture.services() as (blobs, _, store, _, _, entries):
                        self_check, = queue_refs(payload, blobs=blobs, store=store,
                                                 entries=entries, pipeline="v1")
                        assert self_check == ref
                    code, _ = http(DURABLE + "/orchestrators/t23_durable_pdf/" + ref.instance, ref.payload())
                    assert code == 202
                    wait_for(lambda: completed(ref.instance))
                fixture.verify()
                print("Passed: killed an activity worker, honored a 4-second provider hint, "
                      "reused three ranges, and published 17 pages once. "
                      + ("Service Bus emulator delivered the original and duplicate." if broker else
                         "Direct Durable start: Service Bus not exercised."))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--broker", action="store_true")
    run(parser.parse_args().broker)
