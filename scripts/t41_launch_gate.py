"""Offline, fail-closed first-write and later-stage gate for one T41 proof."""
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
import json
from decimal import Decimal
import re

from t22_deadline import utc
from t40_check_preview import check
from t40_launch_gate import BUDGET, money, verify_ci, verify_cleanup
from t41_inventory import CombinedStagingRun, FiveModalityStagingRun, inventory, reviewed, fingerprint
from t22_deadline import SUBSCRIPTION
from t40_teardown import stage_stack
from t43_dual_package import checked_manifest, hash_json
from staging_names import D12_RUN, names_for

HEX = re.compile(r"[a-f0-9]{64}")
ACCESS = {
    "temporary_entra_cleanup_armed",
    "synthetic_github_app_cleanup_armed",
    "exact_key_vault_access_cleanup_armed",
    "vault_link_approved",
    "external_vault_connection_cleanup_armed",
    "temporary_github_settings_cleanup_armed",
    "storage_exception_scope_approved",
    "video_storage_exception_scope_approved",
}


def access_for(run):
    if isinstance(run, FiveModalityStagingRun):
        return (ACCESS - {"external_vault_connection_cleanup_armed", "video_storage_exception_scope_approved"}) | {"disposable_vault_scope_approved"}
    if isinstance(run, CombinedStagingRun):
        return (ACCESS - {"external_vault_connection_cleanup_armed"}) | {"disposable_vault_scope_approved"}
    return ACCESS


D09_PROJECT_GROUPS = frozenset((
    "fdrt39p-r191722p-infra",
    "fdrt39p-r191722p-proof",
    "fdrt39p-r191954p-infra",
    "fdrt39p-r191954p-proof",
    "fdrt39r-r191115a-infra",
    "fdrt39r-r191115a-proof",
    "fdrt39r-r191500b-infra",
    "fdrt39r-r191500b-proof",
    "fdrt40-c41d23a01-infra",
    "fdrt40-c41d23a01-proof",
    "fdrt40-c41f23d02-infra",
    "fdrt40-c41f23d02-proof",
    "fdrt40-c41f23d03-infra",
    "fdrt40-c41f23d03-proof",
    "fdrt40-c41f23d04-infra",
    "fdrt40-c41f23d04-proof",
    "fdrt40-c41f23d05-infra",
    "fdrt40-c41f23d05-proof",
    "fdrt40-c41f23d06-infra",
    "fdrt40-c41f23d06-proof",
    "fdrt40-c41f23d07-infra",
    "fdrt40-c41f23d07-proof",
    "fdrt40-c41f23d08-infra",
    "fdrt40-c41f23d08-proof",
    "fdrt40-c41f23d09-infra",
    "fdrt40-c41f23d09-proof",
    "fdrt40-r200343a-infra",
    "fdrt40-r200343a-proof",
    "fdrt40-r210412b-infra",
    "fdrt40-r210412b-proof",
    "fdrt40-r220825a-infra",
    "fdrt40-r220825a-proof",
    "fdrt40-r22t40b1-infra",
    "fdrt40-r22t40b1-proof",
    "me_fdrsmk-t12093237_rag_foundry_test_uksouth",
    "me_fdrt22-t22011312_rag_foundry_test_uksouth",
    "me_fdrt22-t22cfdee8_rag_foundry_test_uksouth",
    "rag_foundry_test",
))
D09_RUN_GROUPS = frozenset(("fdrt40-c41f23d09-infra", "fdrt40-c41f23d09-proof"))
D10_RUN_GROUPS = frozenset(("fdrt40-c41f23d10-infra", "fdrt40-c41f23d10-proof"))
D10_PROJECT_GROUPS = D09_PROJECT_GROUPS | D10_RUN_GROUPS
D11_RUN_GROUPS = frozenset(("fdrt40-c41f23d11-infra", "fdrt40-c41f23d11-proof"))
D11_PROJECT_GROUPS = D10_PROJECT_GROUPS | D11_RUN_GROUPS

def verify_d09_posted_ledger(cost, run, pin, commit, posted, allowance):
    """Credit only exact current-run posted spend from a complete fresh query.

    Without a ledger, retain the entire allowance. Malformed or ambiguous
    supplied attribution cannot reduce reserves: reject before any paid write.
    """
    if run.run_id not in ("c41f23d09", "c41f23d10", "c41f23d11"):
        raise ValueError("Exact current-run cost scope required")
    is_d10 = run.run_id == "c41f23d10"
    is_d11 = run.run_id == "c41f23d11"
    project_groups = D11_PROJECT_GROUPS if is_d11 else D10_PROJECT_GROUPS if is_d10 else D09_PROJECT_GROUPS
    run_groups = D11_RUN_GROUPS if is_d11 else D10_RUN_GROUPS if is_d10 else D09_RUN_GROUPS
    ledger_name = "d11_cost_ledger" if is_d11 else "d10_cost_ledger" if is_d10 else "d09_cost_ledger"
    attribution_name = "d11_attributed_posted_inr" if is_d11 else "d10_attributed_posted_inr" if is_d10 else "d09_attributed_posted_inr"
    if ledger_name not in cost:
        if is_d11:
            raise ValueError("D11 requires exact grouped ledger for prior no-charge verification")
        return Decimal(0)
    ledger = cost[ledger_name]
    if not isinstance(ledger, dict):
        raise ValueError("D09 cost ledger is ambiguous")
    if (not HEX.fullmatch(str(cost.get(ledger_name+"_sha256", "")))
            or hash_json(ledger) != cost[ledger_name+"_sha256"]
            or ledger.get("run") != run.run_id or ledger.get("commit") != commit
            or ledger.get("manifest_sha256") != pin or ledger.get("currency") != "INR"
            or ledger.get("observed_at") != cost["observed_at"]
            or ledger.get("query_complete") is not True
            or ledger.get("group_scope_sha256") != hash_json(sorted(project_groups))
            or not HEX.fullmatch(str(ledger.get("query_response_sha256", "")))
            or ledger.get("query_response_sha256") != cost.get("posted_query_sha256")):
        raise ValueError("D09 cost ledger lacks exact fresh query binding")
    groups = ledger.get("posted_by_group")
    if not isinstance(groups, dict) or set(groups) != project_groups:
        raise ValueError("D09 cost ledger lacks exact complete project group scope")
    values = {name: money(value) for name, value in groups.items()}
    # The independently captured normalized Cost Management result must be
    # present, not just a claimed digest. Match its query timestamp and exact
    # scope, independently sum the unique returned rows, and account for
    # omitted zero groups only when pagination is explicitly absent.
    result = cost.get("posted_query")
    if (not isinstance(result, dict)
            or hash_json(result) != ledger["query_response_sha256"]
            or result.get("observed_at") != cost["observed_at"]
            or result.get("group_scope") != sorted(project_groups)
            or result.get("nextLink") is not None or "nextLink" not in result
            or not isinstance(result.get("rows"), list)):
        raise ValueError("D09 cost ledger missing exact reviewed grouped query result")
    queried = dict.fromkeys(project_groups, Decimal(0))
    seen = set()
    for row in result["rows"]:
        if (not isinstance(row, dict) or set(row) != {"ResourceGroupName", "PreTaxCost", "Currency"}
                or row.get("Currency") != "INR" or not isinstance(row.get("ResourceGroupName"), str)):
            raise ValueError("D09 invalid grouped cost row")
        name = row["ResourceGroupName"].casefold()
        if name not in project_groups or name in seen:
            raise ValueError("D09 duplicated or out-of-scope grouped cost row")
        seen.add(name)
        queried[name] = money(row["PreTaxCost"])
    if not seen or queried != values:
        raise ValueError("D09 cost ledger attribution differs from grouped cost query")
    if sum(values.values(), Decimal(0)) != posted or money(ledger.get("project_posted_inr")) != posted:
        raise ValueError("D09 cost ledger aggregate differs from reviewed project posted total")
    if is_d11 and any(values[name] != Decimal(0) for name in D10_RUN_GROUPS):
        raise ValueError("D11 prior D10 nonzero charge requires separately reviewed reconciliation")
    attributed = sum((values[name] for name in run_groups), Decimal(0))
    if money(ledger.get(attribution_name)) != attributed:
        raise ValueError("D09 cost ledger attribution differs from exact proof/infra groups")
    if attributed > allowance:
        raise ValueError("D09 current-run posted spend exceeds full allowance")
    return attributed


def verify_d09_liability(cost, approval, now, run, pin, commit, posted, unsettled, prior_tax):
    """Require one exact reviewed immutable reconciliation, plus each fresh cost readback.

    Reconciliation pins the incurred D08 upper bound and attributable posting
    at review. Later posting increases remain conservatively charged until a
    newly reviewed reconciliation/approval is supplied; no automatic release.
    """
    r = cost.get("liability_reconciliation")
    if not isinstance(r, dict) or not HEX.fullmatch(str(approval.get("liability_reconciliation_sha256", ""))):
        raise ValueError("D09 exact liability reconciliation and owner pin required")
    if hash_json(r) != approval["liability_reconciliation_sha256"]:
        raise ValueError("D09 liability reconciliation pin mismatch")
    if (r.get("run") != run.run_id or r.get("commit") != commit or r.get("manifest_sha256") != pin
            or r.get("budget_approval_message_id") != approval["budget_approval_message_id"]
            or r.get("d08_teardown_verified") is not True
            or r.get("prior_admin_cleanup_verified") is not True
            or r.get("current_credit_verified") is not True
            or not all(HEX.fullmatch(str(r.get(k, ""))) for k in
                       ("d08_liability_evidence_sha256", "posted_group_receipt_sha256"))):
        raise ValueError("D09 liability reconciliation lacks exact scope and reviewed evidence")
    if run.run_id in ("c41f23d10", "c41f23d11") and (r.get("d09_paid_launch_started") is not False
            or r.get("d09_no_paid_stacks_verified") is not True or r.get("d09_admin_cleanup_verified") is not True
            or not HEX.fullmatch(str(r.get("d09_cleanup_evidence_sha256", "")))):
        raise ValueError("D10 requires independently reviewed D09 no-paid-launch and cleanup evidence")
    if run.run_id == "c41f23d11" and (r.get("d10_paid_launch_started") is not False
            or r.get("d10_no_paid_stacks_verified") is not True or r.get("d10_admin_cleanup_verified") is not True
            or r.get("d10_attributed_posted_inr") != "0"
            or not HEX.fullmatch(str(r.get("d10_cleanup_evidence_sha256", "")))):
        raise ValueError("D11 requires independently reviewed D10 no-paid-launch, zero costs and cleanup evidence")
    try:
        observed = utc(r["observed_at"])
        budget_observed = utc(approval["budget_approval_observed_at"])
        launch_observed = utc(approval["observed_at"])
    except (KeyError, ValueError, TypeError):
        raise ValueError("D09 fresh budget and liability observation required") from None
    if (not utc(run.started)-timedelta(minutes=30) <= observed <= launch_observed <= now
            or not utc(run.started)-timedelta(hours=2) <= budget_observed <= launch_observed
            or observed > utc(cost["observed_at"])):
        raise ValueError("D09 stale or future liability/budget evidence")
    try:
        before = money(r["prior_unsettled_before_attribution_inr"])
        d06 = money(r["d06_attributed_posted_inr"])
        historical = money(r["historical_posted_anchor_inr"])
        old = money(r["remaining_old_unsettled_inr"])
        gross = money(r["d08_gross_liability_upper_bound_inr"])
        attributed = money(r["d08_attributed_posted_inr"])
        d08_unposted = money(r["d08_unposted_inr"])
        reviewed_posted = money(r["posted_at_reconciliation_inr"])
    except (KeyError, ValueError, TypeError):
        raise ValueError("D09 missing exact historical and D08 liability amounts") from None
    if (before != Decimal("3500.00") or d06 != Decimal("434.66")
            or historical != Decimal("3656.06") or old < before-d06):
        raise ValueError("D09 earlier reserve reduction lacks documented D06 attribution")
    if (reviewed_posted < historical or posted < reviewed_posted or gross <= Decimal(0)
            or attributed > gross or attributed > reviewed_posted-historical
            or d08_unposted != gross-attributed):
        raise ValueError("D09 D08 liability upper bound or attributed posting invalid")
    if unsettled < old+d08_unposted or prior_tax < Decimal("500"):
        raise ValueError("D09 revised cap requires complete old and D08 reserves and tax")


D12_RUN_GROUPS = frozenset((names_for(D12_RUN).resource_group, names_for(D12_RUN).managed_group))
D12_PROJECT_GROUPS = D11_PROJECT_GROUPS | D12_RUN_GROUPS
D12_PLANNING_CAP = Decimal("12500")
D12_ALLOWANCE = Decimal("2000")
D11_CONSERVATIVE_GROSS_FLOOR = Decimal("2000")
OWNER_MESSAGE = re.compile(r"Sentinel_[a-f0-9]{32}")


# Opaque SHA-256 commitments from independently verified D11 final shifted
# manifest and sanitized cleanup/first-write/quote payloads. No approval IDs,
# credentials or raw historical receipts are embedded in source.
D11_REVIEWED_MANIFEST_SHA256 = "b65f8de0935ac98ad5c04bfdb03b82d184a8a6b5440a6afaf428cd38f61921be"
D11_REVIEWED_RUNTIME_SHA256 = "dcbfb916631265cbda77b338baca4b11b4d1cb3c8bb2440f45854e9a74c5da15"
D11_REVIEWED_ADMIN_SHA256 = "6c9086daf25b507e28ddf12c312ae95a7c52af5c1c7440a6fdfb17662680948a"
D11_REVIEWED_INCURRED_SHA256 = "d5da7f1bd9e4f91114c11cb4702591a0462c4f0755d1fa35065c452871137ea7"
D12_NAMING_RESOLVER_SHA256 = "7c0cdfa19fd93e1c059446ed94e1855ddbd8088b848275e53c1528193d69f2b0"
D12_POLICY = {"version":"d12-cost-v2","project_cap_inr":"12500","maximum_total_inr":"2000",
    "prior_old_reserve_floor_inr":"3065.34","d08_gross_floor_inr":"1100","d11_gross_floor_inr":"2000",
    "prior_tax_floor_inr":"500","budget_freshness_minutes":120,"cost_freshness_minutes":30,
    "first_write_window_minutes":10,"cleanup_after_minutes":245,"hard_expiry_after_minutes":345,
    "profile":"five-modalities-video-parked","exact_groups":44,"first_write_requires_zero_posted":True}


def d12_budget_plan(commit, started):
    """Reviewed deterministic pre-setup scope, expressly NOT an actual manifest.

    A zero watch and zero sender UUID are placeholders solely for the exact
    planned resource template; the eventual real manifest has its own pin and
    independently observed actual scope/teardown/role binding.
    """
    if not re.fullmatch(r"[a-f0-9]{40}",str(commit)):
        raise ValueError("D12 exact source commit required")
    start=utc(started); cleanup=start+timedelta(minutes=245)
    resolver=Path(__file__).resolve().parents[1]/"src/foundry_rag/staging_names.py"
    if sha256(resolver.read_bytes()).hexdigest()!=D12_NAMING_RESOLVER_SHA256:
        raise ValueError("D12 exact naming resolver differs")
    synthetic=FiveModalityStagingRun.new(D12_RUN,start,"0"*32,cleanup)
    template=inventory(synthetic,"00000000-0000-0000-0000-000000000000")
    return {"run":D12_RUN,"source_commit":commit,"planned_start":start.isoformat(),
            "cleanup":synthetic.cleanup,"hard_expiry":synthetic.expires,
            "naming_profile":names_for(D12_RUN).profile,"resolver_sha256":D12_NAMING_RESOLVER_SHA256,
            "project_cap_inr":"12500","maximum_total_inr":"2000","group_scope":sorted(D12_PROJECT_GROUPS),
            "group_scope_sha256":hash_json(sorted(D12_PROJECT_GROUPS)),"budget_policy_sha256":hash_json(D12_POLICY),
            "inventory_template_sha256":fingerprint(template),"template_only":True,"resource_count":134}


def d12_cost_request():
    return {"type":"ActualCost","timeframe":"MonthToDate","dataset":{"granularity":"None",
        "aggregation":{"total":{"name":"PreTaxCost","function":"Sum"}},
        "filter":{"dimensions":{"name":"ResourceGroupName","operator":"In","values":sorted(D12_PROJECT_GROUPS)}},
        "grouping":[{"type":"Dimension","name":"ResourceGroupName"}]}}


def d12_query_provenance(raw_text):
    """Bind the raw authenticated Cost Management response, not entered totals."""
    if not isinstance(raw_text,str) or not 1<=len(raw_text.encode())<=1024*1024:
        raise ValueError("D12 requires the complete bounded raw Cost Management JSON")
    request=d12_cost_request()
    return {"service":"Azure Cost Management","subscription_id":SUBSCRIPTION,
            "method":"POST","api_version":"2023-11-01","authenticated_read_only":True,
            "request":request,"request_sha256":hash_json(request),
            "raw_response_json":raw_text,"raw_response_sha256":sha256(raw_text.encode()).hexdigest()}


def d12_normalize_raw(raw_text):
    """Only the exact filtered grouped response from authenticated az rest."""
    def unique_pairs(pairs):
        result={}
        for key,value in pairs:
            if key in result:
                raise ValueError("duplicate raw JSON member")
            result[key]=value
        return result
    try:
        raw=json.loads(raw_text,parse_float=Decimal,object_pairs_hook=unique_pairs)
    except (ValueError,TypeError):
        raise ValueError("D12 raw grouped cost response is invalid") from None
    if (not isinstance(raw,dict) or set(raw)!={"nextLink","columns","rows"}
            or raw["nextLink"] is not None or not isinstance(raw["columns"],list)
            or not isinstance(raw["rows"],list)):
        raise ValueError("D12 raw response incomplete or paginated")
    cols=[c.get("name") for c in raw["columns"]]
    if len(cols)!=3 or set(cols)!={"PreTaxCost","ResourceGroupName","Currency"}:
        raise ValueError("D12 raw grouped cost columns differ")
    rows=[]
    for row in raw["rows"]:
        if not isinstance(row,list) or len(row)!=3:
            raise ValueError("D12 raw grouped cost row differs")
        v=dict(zip(cols,row))
        if not isinstance(v["ResourceGroupName"],str):
            raise ValueError("D12 raw group name differs")
        rows.append({"ResourceGroupName":v["ResourceGroupName"].casefold(),
                     "PreTaxCost":str(money(v["PreTaxCost"])),"Currency":v["Currency"]})
    return sorted(rows,key=lambda row:row["ResourceGroupName"])


def verify_d11_receipts(r, start):
    manifest=r.get("d11_manifest")
    runtime=r.get("d11_runtime_cleanup_evidence")
    admin=r.get("d11_admin_cleanup_evidence")
    incurred=r.get("d11_incurred_evidence")
    if (not all(isinstance(x,dict) for x in (manifest,runtime,admin,incurred))
            or r.get("d11_manifest_sha256")!=D11_REVIEWED_MANIFEST_SHA256
            or fingerprint(manifest)!=D11_REVIEWED_MANIFEST_SHA256
            or hash_json(runtime)!=D11_REVIEWED_RUNTIME_SHA256
            or hash_json(admin)!=D11_REVIEWED_ADMIN_SHA256
            or hash_json(incurred)!=D11_REVIEWED_INCURRED_SHA256
            or r.get("d11_cleanup_evidence_sha256")!=hash_json(runtime)
            or r.get("d11_admin_cleanup_evidence_sha256")!=hash_json(admin)):
        raise ValueError("D12 prior D11 immutable actual manifest and sanitized cleanup/usage receipts differ")
    prior_run,prior_stages=reviewed(manifest,D11_REVIEWED_MANIFEST_SHA256)
    if (prior_run.run_id!="c41f23d11" or sum(map(len,prior_stages.values()))!=134
            or any(x.get("run")!="c41f23d11" or x.get("manifest_sha256")!=D11_REVIEWED_MANIFEST_SHA256 for x in (runtime,admin,incurred))
            or runtime.get("count")!=134
            or not all(runtime.get(k) is True for k in ("independent_guard_preserved","infra_absent","roles_absent","stacks_absent"))
            or not all(admin.get(k) is True for k in ("core_134_absent","entra_cleanup_verified","fixture_app_key_verified",
                       "persistent_group_and_repos_preserved","proof_and_infra_groups_absent"))
            or admin.get("github_environments_absent")!=2 or admin.get("github_variables_absent")!=16
            or admin.get("role_definitions_absent")!=3 or admin.get("role_grants_absent")!=3
            or admin.get("guard_conclusion")!="success"
            or incurred.get("commit")!=r.get("d11_source_commit")
            or not Decimal(0)<money(incurred.get("quote_total_with_tax"))<=D11_CONSERVATIVE_GROSS_FLOOR
            or not utc(prior_run.started)<=utc(incurred["first_write_at"])<=utc(prior_run.started)+timedelta(minutes=10)
            or utc(incurred["cleanup_at"])!=utc(prior_run.cleanup)
            or not utc(incurred["first_write_at"])<=utc(runtime["at"])<=utc(admin["at"])<start
            or utc(runtime["at"])!=utc(r["d11_cleanup_observed_at"])
            or utc(admin["at"])!=utc(r["d11_admin_cleanup_observed_at"])):
        raise ValueError("D12 prior D11 exact incurred and cleanup evidence invalid")
    return incurred


def d12_first_write_verified(evidence, run, pin, commit, now):
    if not isinstance(evidence,dict):
        raise ValueError("D12 current posting needs verified actual first write")
    marker=evidence.get("submission"); proof=evidence.get("verified_foundation")
    exact={"run":D12_RUN,"commit":commit,"manifest_sha256":pin}
    template=inventory(run,"00000000-0000-0000-0000-000000000000")
    if (not isinstance(marker,dict) or not isinstance(proof,dict)
            or any(marker.get(k)!=v for k,v in exact.items())
            or marker.get("stage")!="foundation" or proof.get("manifest_sha256")!=pin
            or proof.get("stack_id")!=stage_stack(run,"foundation")
            or proof.get("provisioning_state")!="Succeeded" or proof.get("count")!=56
            or proof.get("resource_ids_sha256")!=hash_json(sorted(template["stages"]["foundation"],key=lambda x:x["id"]))
            or evidence.get("submission_sha256")!=hash_json(marker)
            or evidence.get("verified_foundation_sha256")!=hash_json(proof)):
        raise ValueError("D12 first-write and verified exact foundation evidence mismatch")
    try:
        at=utc(marker["attempted_at"]);verified=utc(proof["at"])
        if not utc(run.started)<=at<=utc(run.started)+timedelta(minutes=10) or not at<=verified<=now:
            raise ValueError
    except (KeyError,TypeError,ValueError):
        raise ValueError("D12 first-write evidence outside exact launch window") from None
    return at


def d12_grouped_values(query, observed_at):
    """A normalized, complete INR query over exactly the 44 project groups."""
    if (not isinstance(query, dict) or query.get("observed_at") != observed_at
            or query.get("group_scope") != sorted(D12_PROJECT_GROUPS)
            or "nextLink" not in query or query["nextLink"] is not None
            or not isinstance(query.get("rows"), list)):
        raise ValueError("D12 requires an exact complete grouped query")
    provenance=query.get("provenance")
    if (not isinstance(provenance,dict) or not isinstance(provenance.get("raw_response_json"),str)
            or provenance!=d12_query_provenance(provenance["raw_response_json"])
            or query["rows"]!=d12_normalize_raw(provenance["raw_response_json"])):
        raise ValueError("D12 authenticated raw grouped response provenance/normalization differs")
    values = dict.fromkeys(D12_PROJECT_GROUPS, Decimal(0))
    seen = set()
    for row in query["rows"]:
        if (not isinstance(row, dict) or set(row) != {"ResourceGroupName","PreTaxCost","Currency"}
                or row.get("Currency") != "INR" or not isinstance(row.get("ResourceGroupName"), str)):
            raise ValueError("D12 invalid grouped cost row")
        name = row["ResourceGroupName"].casefold()
        if name not in D12_PROJECT_GROUPS or name in seen:
            raise ValueError("D12 duplicate or foreign grouped cost row")
        seen.add(name)
        values[name] = money(row["PreTaxCost"])
    if not seen:
        raise ValueError("D12 grouped cost query is empty")
    return values


def verify_d12_cost(cost, approval, now, run, pin, commit):
    """A separate owner-approved D12 run, never a planning-cap authorization.

    Keep the previous D11 full approved allowance as a conservative reserve
    floor, not a guarantee of actual gross liability; independently review
    actual D11 incurred exposure and cleanup. Credit only exact attributable
    group postings. All prior reserve reductions require review, not estimates.
    """
    names = names_for(D12_RUN)
    if (not isinstance(run, FiveModalityStagingRun) or run.stack != names.prefix
            or run.resource_group != names.resource_group):
        raise ValueError("D12 exact meaningful five-input scope required")
    if (approval.get("project_cap_inr") != "12500" or approval.get("maximum_total_inr") != "2000"
            or approval.get("budget_action") != "one-paid-run"
            or approval.get("fresh_paid_run_approved") is not True):
        raise ValueError("D12 paid staging is not authorized: exact D08/D09 approvals cannot be reused; separate fresh paid-run approval required")
    bound = {"run":D12_RUN,"commit":commit,"manifest_sha256":pin}
    if (not isinstance(pin,str) or not HEX.fullmatch(pin) or not re.fullmatch(r"[a-f0-9]{40}",str(commit))
            or any(approval.get(k)!=v for k,v in bound.items())
            or approval.get("approved_by")!=69972736 or approval.get("synthetic_only") is not True
            or approval.get("single_run") is not True or approval.get("combined_tasks")!=["T41","T42","T43"]
            or approval.get("release_profile")!="five-modalities-video-parked"):
        raise ValueError("D12 exact owner-approved source, manifest and five-input scope required")
    planning_id = approval.get("planning_cap_approval_message_id")
    budget_id = approval.get("budget_approval_message_id")
    launch_id = approval.get("message_id")
    if (not all(isinstance(x,str) and OWNER_MESSAGE.fullmatch(x) for x in (planning_id,budget_id,launch_id))
            or len({planning_id,budget_id,launch_id})!=3):
        raise ValueError("D12 requires distinct planning, fresh budget and launch approval messages")
    planning = cost.get("planning_cap_approval_evidence")
    budget = cost.get("budget_approval_evidence")
    if (not isinstance(planning,dict) or not isinstance(budget,dict)
            or not all(HEX.fullmatch(str(approval.get(k,""))) for k in ("planning_cap_approval_evidence_sha256","budget_approval_evidence_sha256"))
            or hash_json(planning)!=approval["planning_cap_approval_evidence_sha256"]
            or hash_json(budget)!=approval["budget_approval_evidence_sha256"]
            or planning.get("message_id")!=planning_id or planning.get("approved_by")!=69972736
            or planning.get("run")!=D12_RUN or planning.get("project_cap_inr")!="12500"
            or planning.get("planning_only") is not True or planning.get("delivery_timestamp_verified") is not True
            or budget.get("message_id")!=budget_id or budget.get("approved_by")!=69972736
            or budget.get("run")!=D12_RUN or budget.get("source_commit")!=commit
            or budget.get("planning_cap_approval_message_id")!=planning_id
            or budget.get("budget_action")!="one-paid-run" or budget.get("fresh_paid_run_approved") is not True
            or budget.get("delivery_timestamp_verified") is not True
            or budget.get("project_cap_inr")!="12500" or budget.get("maximum_total_inr")!="2000"
            or cost.get("budget_approval_message_id")!=budget_id
            or cost.get("planning_cap_approval_evidence_sha256")!=approval["planning_cap_approval_evidence_sha256"]
            or cost.get("budget_approval_evidence_sha256")!=approval["budget_approval_evidence_sha256"]):
        raise ValueError("D12 missing exact independently reviewed budget and planning evidence")
    try:
        start=utc(run.started); now=utc(now); p_at=utc(planning["observed_at"]); b_at=utc(budget["observed_at"])
        launch=utc(approval["observed_at"]); cost_at=utc(cost["observed_at"])
        if (utc(budget["planned_start"])!=start or utc(approval["budget_approval_observed_at"])!=b_at
                or utc(cost["budget_approval_observed_at"])!=b_at
                or not p_at<=b_at<=launch<=min(now,start+timedelta(minutes=10))
                or not start-timedelta(hours=2)<=b_at<=start
                or not timedelta(0)<=now-cost_at<=timedelta(minutes=30)):
            raise ValueError
    except (KeyError,TypeError,ValueError):
        raise ValueError("D12 stale or mismatched action-time budget, launch, or cost evidence") from None
    expected_plan=d12_budget_plan(commit,start)
    actual_plan=cost.get("budget_plan")
    plan_hash=hash_json(expected_plan)
    if (actual_plan!=expected_plan or approval.get("budget_plan_sha256")!=plan_hash
            or cost.get("budget_plan_sha256")!=plan_hash or budget.get("budget_plan_sha256")!=plan_hash
            or utc(run.cleanup)!=utc(expected_plan["cleanup"]) or utc(run.expires)!=utc(expected_plan["hard_expiry"])
            or utc(run.watch_at)!=utc(run.cleanup) or run.watch_id=="0"*32):
        raise ValueError("D12 actual manifest run differs from independently reviewed deterministic budget plan")
    if (cost.get("currency")!="INR" or cost.get("run")!=D12_RUN
            or cost.get("source_commit")!=commit or cost.get("manifest_sha256")!=pin
            or cost.get("unposted_usage_accounted_for") is not True
            or cost.get("project_cap_inr")!="12500" or cost.get("maximum_total_inr")!="2000"):
        raise ValueError("D12 exact cost snapshot binding required")
    posted=money(cost["posted"]); unsettled=money(cost["unsettled_reserve"]); tax=money(cost["prior_tax_reserve"])
    estimate=money(cost["estimated_total_with_tax"])
    if not Decimal(0)<estimate<=D12_ALLOWANCE:
        raise ValueError("D12 tax-inclusive estimate exceeds exact approved allowance")
    query=cost.get("posted_query"); values=d12_grouped_values(query,cost["observed_at"])
    ledger=cost.get("d12_cost_ledger")
    if (not isinstance(ledger,dict) or hash_json(ledger)!=cost.get("d12_cost_ledger_sha256")
            or any(ledger.get(k)!=v for k,v in bound.items()) or ledger.get("currency")!="INR"
            or ledger.get("observed_at")!=cost["observed_at"] or ledger.get("query_complete") is not True
            or ledger.get("group_scope_sha256")!=hash_json(sorted(D12_PROJECT_GROUPS))
            or ledger.get("query_response_sha256")!=hash_json(query)
            or cost.get("posted_query_sha256")!=hash_json(query)
            or not isinstance(ledger.get("posted_by_group"),dict)
            or set(ledger["posted_by_group"])!=D12_PROJECT_GROUPS
            or {k:money(v) for k,v in ledger["posted_by_group"].items()}!=values
            or sum(values.values(),Decimal(0))!=posted or money(ledger.get("project_posted_inr"))!=posted):
        raise ValueError("D12 exact 44-group ledger differs from fresh grouped query")
    def total(rows,groups):return sum((rows[g] for g in groups),Decimal(0))
    d12_attributed=total(values,D12_RUN_GROUPS)
    if money(ledger.get("d12_attributed_posted_inr"))!=d12_attributed or d12_attributed>D12_ALLOWANCE:
        raise ValueError("D12 exact current-run attribution exceeds allowance or differs from query")
    if d12_attributed:
        first=cost.get("first_write_evidence")
        if not isinstance(first,dict) or cost.get("first_write_evidence_sha256")!=hash_json(first):
            raise ValueError("D12 nonzero posting before verified first write is forbidden")
        if d12_first_write_verified(first,run,pin,commit,now)>cost_at:
            raise ValueError("D12 attributed cost predates independently verified actual first write")
    if total(values,D09_RUN_GROUPS|D10_RUN_GROUPS)!=0:
        raise ValueError("D12 earlier no-paid run has unexpected cost; reconcile separately")
    r=cost.get("liability_reconciliation")
    # Reuse every existing earlier-reserve check, not any previous approval.
    verify_d09_liability(cost,approval,now,run,pin,commit,posted-d12_attributed,unsettled,tax)
    if (r.get("project_cap_inr")!="12500" or r.get("planning_cap_approval_message_id")!=planning_id
            or r.get("budget_approval_evidence_sha256")!=approval["budget_approval_evidence_sha256"]
            or r.get("planning_cap_approval_evidence_sha256")!=approval["planning_cap_approval_evidence_sha256"]
            or r.get("d09_paid_launch_started") is not False or r.get("d09_no_paid_stacks_verified") is not True
            or r.get("d09_admin_cleanup_verified") is not True or r.get("d10_paid_launch_started") is not False
            or r.get("d10_no_paid_stacks_verified") is not True or r.get("d10_admin_cleanup_verified") is not True
            or r.get("d10_attributed_posted_inr")!="0"
            or r.get("d11_run_id")!="c41f23d11" or r.get("d11_paid_launch_started") is not True
            or r.get("d11_source_commit")!="3e619c4b959f35881541b1e3f0849cbffc390e7e"
            or r.get("d11_teardown_verified") is not True or r.get("d11_admin_cleanup_verified") is not True
            or r.get("d11_stacks_absent") is not True or r.get("d11_roles_absent") is not True
            or type(r.get("d11_resources_absent_count")) is not int or r["d11_resources_absent_count"]!=134
            or r.get("d11_liability_independently_reviewed") is not True
            or not all(HEX.fullmatch(str(r.get(k,""))) for k in (
                "d09_cleanup_evidence_sha256","d10_cleanup_evidence_sha256","d11_manifest_sha256",
                "d11_cleanup_evidence_sha256","d11_admin_cleanup_evidence_sha256",
                "d11_liability_evidence_sha256","credit_evidence_sha256"))):
        raise ValueError("D12 requires exact prior D09/D10/D11 cleanup and independently reviewed D11 liability evidence")
    incurred=verify_d11_receipts(r,start)
    if r.get("budget_plan_sha256")!=plan_hash:
        raise ValueError("D12 liability reconciliation lacks exact deterministic budget plan pin")
    prior_query=r.get("reviewed_posted_query")
    prior=d12_grouped_values(prior_query,r["observed_at"])
    if (hash_json(prior_query)!=r["posted_group_receipt_sha256"]
            or total(prior,D12_RUN_GROUPS)!=0 or total(prior,D09_RUN_GROUPS|D10_RUN_GROUPS)!=0
            or any(values[g]<prior[g] for g in D12_PROJECT_GROUPS)
            or sum(prior.values(),Decimal(0))!=money(r["posted_at_reconciliation_inr"])):
        raise ValueError("D12 immutable prior grouped query or monotonic posting evidence differs")
    d06=total(prior,{"fdrt40-c41f23d06-proof","fdrt40-c41f23d06-infra"})
    d08=total(prior,{"fdrt40-c41f23d08-proof","fdrt40-c41f23d08-infra"})
    d11=total(prior,D11_RUN_GROUPS)
    gross08=money(r["d08_gross_liability_upper_bound_inr"]); gross11=money(r["d11_gross_liability_upper_bound_inr"])
    unposted11=money(r["d11_unposted_inr"])
    if (d06<Decimal("434.66") or gross08<Decimal("1100") or money(r["d08_attributed_posted_inr"])!=d08
            or gross11<D11_CONSERVATIVE_GROSS_FLOOR or money(r["d11_attributed_posted_inr"])!=d11
            or d11>gross11 or unposted11!=gross11-d11):
        raise ValueError("D12 prior D08/D11 liability and exact attributed posting invalid")
    liability=r.get("d11_liability_evidence")
    expected_liability={"run":"c41f23d11","manifest_sha256":D11_REVIEWED_MANIFEST_SHA256,
        "incurred_evidence_sha256":hash_json(incurred),"runtime_cleanup_sha256":r["d11_cleanup_evidence_sha256"],
        "admin_cleanup_sha256":r["d11_admin_cleanup_evidence_sha256"],"reviewed_at":r["observed_at"],
        "reviewed_group_query_sha256":r["posted_group_receipt_sha256"],"independently_reviewed":True,
        "gross_reserve_inr":str(gross11),"attributed_posted_inr":str(d11),"unposted_reserve_inr":str(unposted11),
        "conservative_floor_not_guaranteed_upper_bound":True}
    if liability!=expected_liability or hash_json(liability)!=r["d11_liability_evidence_sha256"]:
        raise ValueError("D12 independently reviewed D11 actual liability payload differs")
    minimum=money(r["remaining_old_unsettled_inr"])+money(r["d08_unposted_inr"])+unposted11
    if unsettled<minimum or tax<Decimal("500"):
        raise ValueError("D12 requires full independently reconciled unsettled and tax reserves")
    try:
        credit_at=utc(r["credit_observed_at"])
        if (not start-timedelta(minutes=30)<=credit_at<=utc(r["observed_at"])<=launch
                or not utc(r["d11_cleanup_observed_at"])<=utc(r["d11_admin_cleanup_observed_at"])<start
                or money(r["remaining_credit_inr"])<unsettled+tax+D12_ALLOWANCE):
            raise ValueError
    except (KeyError,TypeError,ValueError):
        raise ValueError("D12 fresh actual credit or prior cleanup timing inadequate") from None
    if posted+unsettled+tax+(D12_ALLOWANCE-d12_attributed)>D12_PLANNING_CAP:
        raise ValueError("D12 cumulative project budget would be exceeded")
    return posted


def verify_cost(cost, approval, now, run, pin, commit):
    """Reserve all outstanding charges and the approved whole-test amount."""
    # A planning cap alone cannot authorize a paid D12 launch.
    if run.run_id == D12_RUN:
        return verify_d12_cost(cost,approval,now,run,pin,commit)
    if cost.get("currency") != "INR" or not timedelta(0) <= now - utc(cost["observed_at"]) <= timedelta(minutes=30):
        raise ValueError("refresh actual INR spend")
    if (approval.get("run") != run.run_id or approval.get("manifest_sha256") != pin
            or approval.get("commit") != commit or approval.get("approved_by") != 69972736
            or approval.get("synthetic_only") is not True or approval.get("single_run") is not True
            or not utc(run.started) - timedelta(hours=2) <= utc(approval["observed_at"]) <= now):
        raise ValueError("missing one-time owner approval for the exact T41 run")
    posted = money(cost["posted"])
    unsettled = money(cost["unsettled_reserve"])
    prior_tax = money(cost["prior_tax_reserve"])
    estimate = money(cost["estimated_total_with_tax"])
    allowance = money(approval["maximum_total_inr"])
    if not Decimal(0) < estimate <= allowance:
        raise ValueError("tax-inclusive estimate exceeds exact approved allowance")
    cap = BUDGET
    remaining_allowance = allowance
    if run.run_id in ("c41f23d09", "c41f23d10", "c41f23d11") and not isinstance(run, FiveModalityStagingRun):
        raise ValueError("D09 requires exact five-input profile")
    if isinstance(run, FiveModalityStagingRun) and approval.get("release_profile") != "five-modalities-video-parked":
        raise ValueError("current release approval must explicitly park video")
    if isinstance(run, CombinedStagingRun):
        # Earlier five-input cap approvals remain supported. The exact
        # Revised caps are limited to their exact reviewed five-input run,
        # with a new budget approval and exact launch approval independently pinned.
        # No change to service plan, billing or per-run allowance is implied.
        # Historical six-input proofs stay at 7,000.
        cap = money(approval.get("project_cap_inr"))
        permitted_caps = ({Decimal("7000"), Decimal("7500"), Decimal("9500"), Decimal("10500")}
                          if isinstance(run, FiveModalityStagingRun)
                          else {Decimal("7000")})
        if (approval.get("combined_tasks") != ["T41", "T42", "T43"]
                or cap not in permitted_caps
                or not Decimal(0) < allowance <= Decimal("2000")):
            raise ValueError("exact combined scope and revised owner-approved budget required")
        # The revised cap cannot be used to trade away the recorded reserve.
        if cap == Decimal("7500") and (unsettled < Decimal("1500") or prior_tax < Decimal("500")):
            raise ValueError("revised cap requires full prior unsettled and tax reserves")
        if run.run_id == "c41f23d09" and cap not in (Decimal("9500"), Decimal("10500")):
            raise ValueError("D09 exact approved project cap and reconciliation required")
        if run.run_id == "c41f23d11" and cap != Decimal("10500"):
            raise ValueError("D11 exact approved 10500 project cap and reconciliation required")
        if run.run_id == "c41f23d10" and cap != Decimal("10500"):
            raise ValueError("D10 exact approved 10500 project cap and reconciliation required")
        if cap == Decimal("10500"):
            if (run.run_id not in ("c41f23d09", "c41f23d10", "c41f23d11") or not isinstance(run, FiveModalityStagingRun)
                    or approval.get("budget_action") != "one-paid-run"
                    or approval.get("fresh_paid_run_approved") is not True
                    or not isinstance(cost.get("liability_reconciliation"), dict)
                    or cost["liability_reconciliation"].get("project_cap_inr") != "10500"
                    or money(cost["liability_reconciliation"].get("d08_gross_liability_upper_bound_inr")) < Decimal("933.81")):
                raise ValueError("D09 revised planning cap requires fresh paid-run approval and reconciled D08 reserve")
        if cap in (Decimal("9500"), Decimal("10500")):
            # Preserve D08's previous gate. D09 is a separate exact attempt
            # and additionally binds reconciled old and D08 liability proof.
            if (not isinstance(run, FiveModalityStagingRun)
                    or run.run_id not in ("c41f23d08", "c41f23d09", "c41f23d10", "c41f23d11")
                    or allowance != Decimal("2000")
                    or not re.fullmatch(r"Sentinel_[a-f0-9]{32}", str(approval.get("budget_approval_message_id", "")))
                    or not re.fullmatch(r"Sentinel_[a-f0-9]{32}", str(approval.get("message_id", "")))
                    or approval["budget_approval_message_id"] == approval["message_id"]):
                raise ValueError("exact D11 owner budget and launch approvals required" if run.run_id == "c41f23d11" else "exact D10 owner budget and launch approvals required" if run.run_id == "c41f23d10" else "exact D08/D09 owner budget and launch approvals required")
            if run.run_id == "c41f23d08":
                if unsettled < Decimal("3500") or prior_tax < Decimal("500"):
                    raise ValueError("D08 revised cap requires full prior unsettled and tax reserves")
            else:
                d09_posted = verify_d09_posted_ledger(cost, run, pin, commit, posted, allowance)
                # Reconciliation's reviewed prior spend must not be inflated by
                # later D09 postings. Only the exact current-run part reduces
                # the still-reserved allowance.
                verify_d09_liability(cost, approval, now, run, pin, commit, posted-d09_posted, unsettled, prior_tax)
                remaining_allowance = allowance-d09_posted
    if posted + unsettled + prior_tax + remaining_allowance > cap:
        raise ValueError("cumulative project budget would be exceeded")
    if cost.get("unposted_usage_accounted_for") is not True:
        raise ValueError("prior unsettled usage must be accounted for")
    return posted


def verify_stage(manifest, pin, commit, stage, evidence, now):
    now = utc(now)
    run, _ = reviewed(manifest, pin)
    verify_ci(commit, evidence["ci"])
    posted = verify_cost(evidence["cost"], evidence["approval"], now, run, pin, commit)
    if run.run_id==D12_RUN and stage=="foundation" and money(evidence["cost"]["d12_cost_ledger"]["d12_attributed_posted_inr"])!=0:
        raise ValueError("D12 nonzero current-run posting before first write")
    if isinstance(run, FiveModalityStagingRun):
        # The first Azure write must wait until both exact worker packages
        # have been built, scanned and separately pinned by the owner.
        approval=evidence["approval"]
        dual=evidence.get("dual_package_manifest")
        dual_pin=approval.get("dual_package_manifest_sha256")
        if not isinstance(dual,dict) or not isinstance(dual_pin,str):
            raise ValueError("five-profile exact two-worker release approval required")
        old,new=checked_manifest(dual,dual_pin,run.run_id,commit)
        if (approval.get("baseline_worker_commit")!=old["commit"]
                or approval.get("baseline_worker_sha256")!=old["sha256"]
                or approval.get("candidate_worker_sha256")!=new["sha256"]):
            raise ValueError("five-profile exact two-worker package pins not approved")
        window=evidence.get("dual_sender_window")
        if (not isinstance(window,dict) or window.get("run")!=run.run_id
                or window.get("manifest_sha256")!=pin or window.get("commit")!=commit
                or window.get("dual_manifest_sha256")!=dual_pin
                or window.get("started_epoch")!=int(utc(run.started).timestamp())
                or window.get("cleanup_epoch")!=int(utc(run.cleanup).timestamp())
                or window.get("hard_expiry_epoch")!=int(utc(run.expires).timestamp())
                or any(type(window.get(k)) is not int for k in ("sender_observed_epoch","send_epoch","receiver_cutoff_epoch"))
                or not window["sender_observed_epoch"] < window["send_epoch"] <= window["sender_observed_epoch"]+5400
                or not window["started_epoch"]<=window["send_epoch"]
                or not window["send_epoch"]+900<=window["receiver_cutoff_epoch"]<=window["cleanup_epoch"]
                or window["receiver_cutoff_epoch"]>window["sender_observed_epoch"]+7200
                or stage=="foundation" and now.timestamp()>=window["send_epoch"]):
            raise ValueError("five-profile sender window differs from protected resource deadlines")
    if not utc(run.started) <= now < utc(run.cleanup) - timedelta(minutes=15):
        raise ValueError("insufficient staging time")
    if stage == "foundation" and now > utc(run.started) + timedelta(minutes=10):
        raise ValueError("first-write slot expired")
    cleanup = evidence["teardown"]
    # The protected job and arming receipt must match exactly; its original
    # first-write slot is checked separately from the current later stage.
    verify_cleanup(run, pin, commit, cleanup, evidence["approvals"], evidence["environment_id"],
                   evidence["armed"], utc(run.started), workflow_name="T41 protected staging teardown",
                   environment_name="t41-private-teardown")
    records = evidence["access"]
    if set(records) != access_for(run):
        raise ValueError("missing independently scoped temporary access and exception approvals")
    for name, row in records.items():
        if (row.get("run") != run.run_id or row.get("commit") != commit or row.get("manifest_sha256") != pin
                or row.get("passed") is not True or not HEX.fullmatch(row.get("receipt_sha256", ""))
                or not utc(run.started) - timedelta(minutes=30) <= utc(row["observed_at"]) <= now):
            raise ValueError("scope not confirmed: " + name)
    preview = evidence["preview"]
    if (preview.get("manifest_sha256") != pin or preview.get("commit") != commit
            or preview.get("stage") != stage
            or not timedelta(0) <= now - utc(preview["observed_at"]) <= timedelta(minutes=15)):
        raise ValueError("stale or mismatched exact what-if")
    check(manifest, pin, stage, preview["result"], preview.get("provider_nics", ()), validate_manifest=reviewed)
    return {"stage": stage, "run": run.run_id, "commit": commit, "posted_inr": str(posted),
            "manifest_sha256": pin, "cleanup_at": run.cleanup}


if __name__ == "__main__":
    from argparse import ArgumentParser
    from datetime import datetime, timezone
    from pathlib import Path
    import json

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("manifest_pin")
    parser.add_argument("commit")
    parser.add_argument("stage")
    parser.add_argument("evidence", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_stage(json.loads(args.manifest.read_text()), args.manifest_pin,
                                  args.commit, args.stage, json.loads(args.evidence.read_text(), parse_float=Decimal),
                                  datetime.now(timezone.utc))))
