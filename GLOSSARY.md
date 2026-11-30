# Predictive Grid

A demo that predicts which pole-mounted distribution transformers will fail, using field work records that feed back into the model. All operational data and network owners are fictional.

## Language

### Network and assets

**Transformer**:
A pole-mounted distribution transformer, and the only asset type that is modelled and has work logged against it.
_Avoid_: Asset (when a transformer is specifically meant), unit, TX

**Pole**:
A real, publicly mapped pole location, which may or may not carry a Transformer.
_Avoid_: Site, structure

**Span**:
A stretch of line between two neighbouring Poles in the same Feeder, inferred from Pole locations rather than taken from a mapped route.
_Avoid_: Line (when a single stretch is meant), conductor

**Feeder**:
A synthetic group of Transformers and Spans supplied by one circuit.
_Avoid_: Circuit, line

**Fleet**:
The Transformers in service at the end of the history.
_Avoid_: Population, register

**Study Area**:
The rim of Port Phillip Bay, from Geelong around to the Mornington Peninsula, which is the only area the demo covers.
_Avoid_: Region, Victoria

### People and organisations

**Network Owner**:
A fictional company that owns part of the Fleet and consumes its predictions.
_Avoid_: DNSP, customer, tenant

**Crew Member**:
A field worker who finds Transformers and logs Work Events.
_Avoid_: Lineworker, technician, user

**Crew**:
One truck and the Crew Members who travel in it.
_Avoid_: Team, truck, gang

**Depot**:
A fictional base inside one Network Owner's area where Crews start and end each day.
_Avoid_: Yard, base, warehouse

**Planner**:
A person who uses risk information to decide which work to do next.
_Avoid_: Analyst, scheduler

**Persona**:
The Network Owner the presenter is currently viewing the demo as; it simulates an owner's view for one person and does not secure anything.
_Avoid_: Owner login, role, tenant

### Work and failure

**Work Event**:
A record of work on a Transformer: an Inspection, Repair, Replacement or Fault.
_Avoid_: Job, work order, activity

**Fault**:
A Work Event recording that a Transformer has stopped working properly.
_Avoid_: Outage, incident

**Repair**:
A Work Event recording that a Transformer was fixed and stays on its Pole with the same identity.
_Avoid_: Fix, maintenance

**Replacement**:
A Work Event recording that a Transformer was taken off its Pole and a new one, with a new identity, put in its place.
_Avoid_: Swap, changeout

**Planned Replacement**:
A Replacement with no failure mode, which ends a Transformer's life without counting as a Failure.
_Avoid_: Proactive swap, preventive failure

**Failure**:
The outcome that a Transformer's life ended by failing, shown by a Fault or by a Replacement with a failure mode, counted once per Transformer, and withdrawn if a Repair returns it to service.
_Avoid_: Fault (for the outcome), breakdown

**Failed Awaiting Replacement**:
The state of a Transformer that has a Failure but no Replacement yet.
_Avoid_: Out of service, pending

**Plan**:
A proposed set of daily Crew routes over a number of working days, which is never kept and never changes any record.
_Avoid_: Schedule, roster, work order

**Condition Rating**:
A Crew Member's score from 1 (best) to 5 (worst).
_Avoid_: Health score, grade

### Risk and status

**Risk**:
A Transformer's modelled probability of Failure in the next 12 months.
_Avoid_: Health, likelihood, summer risk

**Risk Band**:
A Transformer's Risk position within the whole Fleet: low, medium, high or critical. "At risk" means high or critical.
_Avoid_: Status, severity

**Replace Status**:
A map label of ok, monitor or replace. For Poles and Spans it comes from rules and for Transformers it derives from Risk Band, Condition Rating and state, and it is never itself a prediction.
_Avoid_: Risk, Risk Band, Replacement

**Driver**:
A factor that explains why one Transformer's Risk is high or low.
_Avoid_: Cause, reason

**Outage Exposure**:
A Transformer's Risk multiplied by the customers it supplies, with a Failed Awaiting Replacement Transformer counted at a Risk of one.
_Avoid_: Value, priority, score

**Champion**:
The model version currently producing the Risk scores.
_Avoid_: Production model, best model

**Challenger**:
A newer model version waiting to be compared with the Champion on the same validation window and promoted in its place.
_Avoid_: Candidate, new model, staging model

### Synthetic world

**Ground Truth**:
The generator's hidden record of each Transformer's true hazard and its causes, never available to the model.
_Avoid_: Labels, actuals

**Planted Effect**:
A deliberate cause of Failure in the synthetic data that the model is expected to rediscover.
_Avoid_: Bias, rule, injected signal

**Bad Batch**:
The Planted Effect on Voltaris Transformers installed from 2008 to 2010.
_Avoid_: Faulty manufacturer, defect cohort

**Thermal Ageing**:
Insulation wear caused by heat from load and ambient temperature, measured against same-age peers.
_Avoid_: Age, wear

**Replay**:
Releasing Held-back Records into the field-record flow during the demo, stated openly by the presenter.
_Avoid_: Simulation, fake data, backfill

**Held-back Records**:
Recent Bad Batch Fault records left out of the first training run so a Replay can show what new field data changes.
_Avoid_: Hidden data, test set
