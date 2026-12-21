.DEFAULT_GOAL := report
.PHONY: devcontainer viewer report report-headless report-png test-harness recover-bench

ifeq ($(OS),Windows_NT)
devcontainer: SHELL := cmd.exe
devcontainer: .SHELLFLAGS := /d /c
devcontainer:
	@powershell.exe -NoProfile -Command "$$ErrorActionPreference='Stop'; $$exe=$$env:EDGE_QA_CODE_EXECUTABLE; if (-not $$exe) { $$cli=(Get-Command code.cmd).Source; $$exe=Join-Path (Split-Path (Split-Path $$cli)) 'Code.exe' }; $$env:ELECTRON_RUN_AS_NODE='1'; $$script=Join-Path (Get-Location) '.devcontainer/devcontainer.cjs'; $$child=Start-Process -FilePath $$exe -ArgumentList ([char]34+$$script+[char]34) -NoNewWindow -Wait -PassThru; exit $$child.ExitCode"
else ifneq ($(WSL_DISTRO_NAME),)
devcontainer:
	@export EDGE_QA_WSL_DISTRO="$(WSL_DISTRO_NAME)" EDGE_QA_LAUNCHER="$$(wslpath -w "$(CURDIR)/.devcontainer/devcontainer.cjs")"; \
	export WSLENV="$${WSLENV:+$$WSLENV:}EDGE_QA_WSL_DISTRO/w:EDGE_QA_LAUNCHER/w"; \
	exec powershell.exe -NoProfile -Command '$$ErrorActionPreference="Stop"; $$exe=$$env:EDGE_QA_CODE_EXECUTABLE; if (-not $$exe) { $$cli=(Get-Command code.cmd).Source; $$exe=Join-Path (Split-Path (Split-Path $$cli)) "Code.exe" }; $$env:ELECTRON_RUN_AS_NODE="1"; $$child=Start-Process -FilePath $$exe -ArgumentList ([char]34+$$env:EDGE_QA_LAUNCHER+[char]34) -NoNewWindow -Wait -PassThru; exit $$child.ExitCode'
else
devcontainer:
	@runtime="$${EDGE_QA_CODE_EXECUTABLE:-}"; \
	if [ -z "$$runtime" ]; then \
		cli=$$(command -v code) || { echo 'Install desktop VS Code and put code on PATH.' >&2; exit 1; }; \
		case "$$cli" in \
			*/snap/bin/code) runtime="$${cli%/bin/code}/code/current/usr/share/code/code" ;; \
			*) cli=$$(readlink -f "$$cli"); runtime="$$(dirname "$$cli")/../code" ;; \
		esac; \
	fi; \
	[ -x "$$runtime" ] || { echo 'Set EDGE_QA_CODE_EXECUTABLE to the VS Code executable.' >&2; exit 1; }; \
	ELECTRON_RUN_AS_NODE=1 exec "$$runtime" .devcontainer/devcontainer.cjs
endif

viewer:
	@.devcontainer/start-viewer.sh

ifeq ($(ROUTER_BROWSER),live)
export DISPLAY := :93
export XAUTHORITY := $(HOME)/.router-viewer/Xauthority
endif

report-headless: private override export ROUTER_BROWSER := headless

report report-headless:
	@python -m scripts.run_dut_tests

report-png:
	@python -m scripts.export_report_png

test-harness:
	@ROUTER_BROWSER=headless python -m pytest -v scripts/harness_tests --output-dir results/harness

recover-bench:
	@python -m scripts.harness.recovery
