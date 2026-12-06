# Thin wrapper around tasks.py (works the same on Windows: python tasks.py <target>)
PY ?= python
.PHONY: setup demo test eval e2e samples
setup:   ; $(PY) tasks.py setup
demo:    ; $(PY) tasks.py demo
test:    ; $(PY) tasks.py test
eval:    ; $(PY) tasks.py eval
e2e:     ; $(PY) tasks.py e2e
samples: ; $(PY) tasks.py samples
