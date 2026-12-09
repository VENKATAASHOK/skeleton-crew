---
name: stack-go
description: Working rules for Go services and modules. Preloaded into backend builders that own Go code.
user-invocable: false
---
# Go

- Checks: `go build ./...`, `go vet ./...`, `go test ./...`. Run `gofmt -l .` and fix anything it lists.
- Handle every returned error. Do not discard with `_` unless the task says why.
- Keep the module path and `go.mod` versions as they are unless the task is about them.
- Table-driven tests in the same package are the norm here; follow the existing test style.
