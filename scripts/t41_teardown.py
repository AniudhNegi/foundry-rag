"""Independent T41 teardown entry point; not yet enabled for any live run."""
from t40_teardown import main
from t41_inventory import reviewed
from staging_names import D12_RUN, names_for
from t41_vault_access import preflight, remove, final_absence

def reviewed_cleanup(manifest, pin):
    run, stages = reviewed(manifest, pin)
    if run.run_id == D12_RUN:
        names = names_for(run.run_id)
        if run.stack != names.prefix or run.resource_group != names.resource_group:
            raise ValueError("D12 teardown requires the exact meaningful namespace")
    return run, stages


if __name__ == "__main__":
    main(validate_manifest=reviewed_cleanup, prefix="T41", extra_preflight=preflight,
         extra_remove=remove, extra_absent=final_absence)
