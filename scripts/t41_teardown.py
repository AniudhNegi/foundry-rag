"""Independent T41 teardown entry point; not yet enabled for any live run."""
from t40_teardown import main
from t41_inventory import reviewed
from t41_vault_access import preflight, remove, final_absence

if __name__ == "__main__":
    main(validate_manifest=reviewed, prefix="T41", extra_preflight=preflight,
         extra_remove=remove, extra_absent=final_absence)
