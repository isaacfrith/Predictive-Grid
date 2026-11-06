# Predictive Grid

A Databricks demo that predicts which pole-mounted distribution transformers will fail, using field work records that feed back into the model. All operational data and network owners are fictional.

## Deploy

```bash
export DATABRICKS_CONFIG_PROFILE=<profile>
databricks bundle validate --strict -t demo
databricks bundle deploy -t demo
```

The deploy creates the catalog through SQL first, because Default Storage catalogs can't be created by the bundle's catalog resource.

## Docs

- [Design decisions](docs/design-decisions.md)
- [Architecture decision records](docs/adr/)
- [Glossary](GLOSSARY.md)
