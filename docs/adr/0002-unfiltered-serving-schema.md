# Unfiltered admin-only serving schema underneath row-filtered gold

Lakebase sync and Delta Shares read from an unfiltered, admin-only `serving` schema rather than from the row-filtered gold tables the spec implies. Tables with their own row filter can't be shared, and how row-filtered sources behave in synced tables is undocumented, so one unfiltered base avoids both limits. Lakebase therefore holds every owner's data and the crew app sees all owners, which fits a field provider serving every network; anything in `serving` must not be exposed to owners directly.
