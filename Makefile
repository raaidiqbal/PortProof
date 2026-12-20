CXX ?= g++
CXXFLAGS ?= -O2 -std=c++17 -Wall -Wextra -Werror
PYTHON ?= python3
CYCLES ?= 100
ROOT := $(if $(filter 0,$(shell id -u)),,sudo)
.PHONY: test demo regression campaign doctor shutdown-test
build/probe: cpp/probe.cpp
	mkdir -p build
	$(CXX) $(CXXFLAGS) $< -o $@

test: build/probe
	$(PYTHON) -B -m unittest discover -s tests -v

doctor: build/probe
	$(ROOT) $(PYTHON) -B -m portproof doctor

shutdown-test: build/probe
	$(ROOT) $(PYTHON) -B -m unittest discover -s integration -v

demo regression: build/probe
	$(ROOT) $(PYTHON) -B -m portproof $@

campaign: build/probe
	$(ROOT) $(PYTHON) -B -m portproof campaign --cycles $(CYCLES)
