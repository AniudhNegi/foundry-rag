"""Independent T41 teardown entry point; not yet enabled for any live run."""
from t40_teardown import main
from t41_inventory import reviewed

if __name__ == "__main__":
    main(validate_manifest=reviewed, prefix="T41")
