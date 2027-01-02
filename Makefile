SPARK = docker run --rm --memory 3g -v "$(CURDIR):/work" gridcast-spark
VOLUME = dbfs:/Volumes/workspace/gridcast/landing

.PHONY: help image download pipeline test validate final-test analysis merit-order r-test lint deploy upload run train reproduce log-results
help:      ## show the commands
	@grep -E '^[a-z-]+:.*##' Makefile
image:     ## build the local Spark image
	docker build -t gridcast-spark .
download:  ## fetch new and changed SMARD weeks into data/
	uv run gridcast-download
pipeline:  ## run every step on local Spark
	$(SPARK) python jobs/run_step.py all --lakehouse data/lakehouse
# Tests use a light Java compiler (faster for many tiny queries) and little memory.
PYTEST = docker run --rm --memory 3g -e SPARK_DRIVER_MEMORY=1g -e JAVA_TOOL_OPTIONS="-XX:TieredStopAtLevel=1 -XX:ReservedCodeCacheSize=256m" -v "$(CURDIR):/work" gridcast-spark python -m pytest -q -p no:cacheprovider
PART_1 = tests/test_pipeline.py tests/test_quality.py
test:      ## run all tests, in two parts so that Java starts fresh and does not run out of memory
	$(PYTEST) $(PART_1)
	$(PYTEST) $(addprefix --ignore=,$(PART_1))
validate:  ## compare all models on the validation year and freeze the best one
	$(SPARK) python jobs/run_experiment.py validate --lakehouse data/lakehouse
final-test: ## judge the frozen model on the final test year (works only once)
	$(SPARK) python jobs/run_experiment.py final-test --lakehouse data/lakehouse
analysis:  ## redraw the charts in docs/analysis.md and docs/error-analysis.md
	$(SPARK) python analysis/market_analysis.py
	$(SPARK) python analysis/error_analysis.py
merit-order: ## export the SMARD hours and run the R merit-order study (docs/merit-order.md)
	$(SPARK) python analysis/merit_order/export_smard.py
	Rscript analysis/merit_order/study.R
r-test:    ## run the R tests of the merit-order study
	cd analysis/merit_order && Rscript -e 'testthat::test_dir("tests", stop_on_failure = TRUE)'
lint:      ## check style
	uvx ruff check . && uvx ruff format --check .
deploy:    ## create or update the schema, volume and job on Databricks
	databricks bundle deploy
upload:    ## copy local batches to Databricks (first setup only; the job downloads by itself)
	databricks fs cp -r data/batches $(VOLUME)
	databricks fs mkdir $(VOLUME)/source
	databricks fs cp --overwrite data/state.json $(VOLUME)/source/state.json
run:       ## run the pipeline job on Databricks
	databricks bundle run pipeline
train:     ## train a new model version on Databricks and apply the promotion rules
	databricks bundle run models --params command=train
reproduce: ## train the champion again from its record and compare
	databricks bundle run models --params command=reproduce
log-results: ## copy the phase 4 results into MLflow (once)
	databricks bundle run models --params command=log-results
