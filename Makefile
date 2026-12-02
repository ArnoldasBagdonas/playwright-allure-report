.DEFAULT_GOAL := report
.PHONY: report report-failure report-all check clean clear viewer

viewer:
	@.devcontainer/start-viewer.sh

ifeq ($(ROUTER_BROWSER),live)
export DISPLAY := :93
export XAUTHORITY := $(HOME)/.router-viewer/Xauthority
report report-failure: viewer
endif

report report-failure:
	@python -m scripts.journey_report

check:
	@ROUTER_BROWSER=headless python -m pytest -v harness_tests --output-dir results/harness

report-all:
	@status=0; $(MAKE) check || status=$$?; \
	$(MAKE) report || status=$$?; exit $$status

clean clear:
	@python -m scripts.journey_report --clean
