PYTHON ?= python3
SOURCES := $(wildcard botrd/*.codon)

# The deploy host may lack CPU instructions available on the CI runner.
target/botrd: $(SOURCES) Makefile
	mkdir -p target
	codon build -release --disable-native -l curl botrd/main.codon -o $@

target/driver: $(SOURCES) tests/driver.codon
	mkdir -p target
	CODON_PATH="$(CURDIR)/botrd" codon build -l curl tests/driver.codon -o $@

.PHONY: test
test: target/botrd target/driver
	$(PYTHON) -m unittest discover -s tests
