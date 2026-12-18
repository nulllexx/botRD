PYTHON ?= python3
SOURCES := $(wildcard botrd/*.codon)

target/botrd: $(SOURCES)
	mkdir -p target
	codon build -release -l curl botrd/main.codon -o $@

target/driver: $(SOURCES) tests/driver.codon
	mkdir -p target
	CODON_PATH="$(CURDIR)/botrd" codon build -l curl tests/driver.codon -o $@

.PHONY: test
test: target/botrd target/driver
	$(PYTHON) -m unittest discover -s tests
