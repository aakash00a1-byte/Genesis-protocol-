"""Stage 4 foundation: a research cycle that cannot skip verification.

The pieces:

* ``ledger``      - append-only, hash-chained record of everything, failures included
* ``hypothesis``  - falsifiable claims; supported needs an independent check,
                    refuted is permanent
* ``cycle``       - ordered stages with evidence gates; no report without a
                    verified result
* ``benchmark``   - a reproducible propositional-logic benchmark with negative
                    controls, plus a Lean adapter that reports ``unavailable``
                    when Lean is not installed instead of claiming a result

The engine on top of those gates:

* ``sources``      - sources with origin, citation and content hash; two copies
                     of one upstream count as one source
* ``claims``       - facts (need a source), assumptions (need what would break
                     them), hypotheses (need a test), unknowns (recorded)
* ``models``       - a formalism, its assumptions and a prediction, hashed
* ``fitting``      - closed-form fits, including a second, independent estimator
* ``simulation``   - RK4 for the nonlinear pendulum
* ``verification`` - a verifier that refuses to check its own producer
* ``engine``       - drives the cycle; a failed check refutes permanently and
                     writes no report
* ``benchmarks``   - five published results reproduced offline and one negative
                     control that must be refuted

What this package still is not: a literature search (sources are a small offline
library of published constants and tables) and not a discovery engine (it
reproduces published results and tests stated hypotheses). No physical experiment
is performed or implied. It does now generate falsifiable hypotheses from study
templates, run numerical experiments and measure their results - and it still
refuses to call anything verified without a check it did not perform itself.

Stdlib only.
"""
from .benchmark import (
    CONTINGENT,
    CONTRADICTION,
    PROBLEMS,
    TAUTOLOGY,
    LeanChecker,
    Problem,
    TruthTableChecker,
    classify,
    run_benchmark,
)

# Stage 4 engine (the part that actually produces and checks results)
from .claims import ASSUMPTION, FACT, HYPOTHESIS, UNKNOWN, Claim, ClaimError, ClaimSet
from .cycle import (
    STAGES,
    MissingEvidenceError,
    ResearchCycle,
    ResearchError,
    StageOrderError,
    VerificationRequiredError,
)
from .datasets import Dataset, DatasetError, integrity_report
from .design import DesignError, ExperimentDesign, Prediction, competing_design
from .discovery import (
    CANDIDATE_DISCOVERY,
    REPRODUCTION,
    DiscoveryError,
    DiscoveryPipeline,
    DiscoveryReport,
    run_discovery,
)
from .engine import (
    MEASURED,
    PUBLISHED,
    SIMULATED,
    UNDECLARED,
    Provenance,
    ResearchEngine,
    ResearchResult,
    Study,
    StudyError,
)
from .fitting import (
    exponential_decay_constant,
    fit_power_law,
    least_squares_line,
    two_point_exponent,
)
from .hypothesis import (
    REFUTED,
    SUPPORTED,
    Hypothesis,
    HypothesisBook,
    HypothesisError,
)
from .ledger import ResearchLedger
from .quarantine import FindingQuarantine, FindingQuarantined
from .literature import (
    CitationError,
    LiteratureError,
    LiteratureResult,
    Paper,
    merge_sources,
)
from .literature import search as search_literature
from .models import Model, ModelError
from .novelty import Assessment, NoveltyError
from .novelty import assess as assess_novelty
from .reproduce import (
    ReproducibilityError,
    ReproducibilityReport,
    check_reproducibility,
    environment_fingerprint,
)
from .simulation import pendulum_period, rk4
from .sources import Source, SourceError, SourceSet, offline_library
from .uncertainty import Estimate, UncertaintyError, autocorrelation, ols_slope, theil_sen_slope
from .verification import (
    CrossMethodVerifier,
    IndependentVerifier,
    SelfVerificationError,
    VerificationNotExecutedError,
    VerificationResult,
)

__all__ = [
    "CONTRADICTION", "CONTINGENT", "PROBLEMS", "TAUTOLOGY",
    "LeanChecker", "Problem", "TruthTableChecker", "classify", "run_benchmark",
    "STAGES", "MissingEvidenceError", "ResearchCycle", "ResearchError",
    "VerificationNotExecutedError", "VerificationResult",
    "StageOrderError", "VerificationRequiredError",
    "REFUTED", "SUPPORTED", "Hypothesis", "HypothesisBook", "HypothesisError",
    "ResearchLedger", "FindingQuarantine", "FindingQuarantined",
    # engine
    "ASSUMPTION", "FACT", "HYPOTHESIS", "UNKNOWN",
    "Claim", "ClaimError", "ClaimSet",
    "ResearchEngine", "ResearchResult", "Study", "StudyError",
    "Provenance", "PUBLISHED", "MEASURED", "SIMULATED", "UNDECLARED",
    "Model", "ModelError",
    "Source", "SourceError", "SourceSet", "offline_library",
    "IndependentVerifier", "CrossMethodVerifier", "VerificationResult",
    "SelfVerificationError",
    "fit_power_law", "two_point_exponent", "least_squares_line",
    "exponential_decay_constant", "pendulum_period", "rk4",
    # discovery loop
    "DesignError", "ExperimentDesign", "Prediction", "competing_design",
    "DiscoveryError", "DiscoveryPipeline", "DiscoveryReport", "run_discovery",
    "REPRODUCTION", "CANDIDATE_DISCOVERY",
    "LiteratureError", "LiteratureResult", "Paper", "CitationError",
    "search_literature", "merge_sources",
    "ReproducibilityError", "ReproducibilityReport",
    "check_reproducibility", "environment_fingerprint",
    # uncertainty, pinned data, novelty
    "Estimate", "UncertaintyError", "ols_slope", "theil_sen_slope", "autocorrelation",
    "Dataset", "DatasetError", "integrity_report",
    "Assessment", "NoveltyError", "assess_novelty",
]
