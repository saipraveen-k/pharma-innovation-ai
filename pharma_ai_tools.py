"""
PHARMA AI - Advanced Agent Tools
Custom tools for specialized pharma research tasks
"""

import json
import logging
from typing import Dict, List, Optional, Any
from abc import ABC, abstractmethod
from datetime import datetime
import requests
from functools import lru_cache

import pharma_ai_sources as sources

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# BASE TOOL INTERFACE
# ═══════════════════════════════════════════════════════════════════════════════

class ResearchTool(ABC):
    """Base class for all research tools"""

    def __init__(self, name: str, description: str):
        self.name = name
        self.description = description
        self.cache = {}

    @abstractmethod
    def execute(self, **kwargs) -> Dict:
        """Execute the tool"""
        pass

    def get_cached(self, key: str) -> Optional[Dict]:
        """Get cached result"""
        return self.cache.get(key)

    def cache_result(self, key: str, result: Dict, ttl_hours: int = 24):
        """Cache result with TTL"""
        self.cache[key] = {
            "data": result,
            "cached_at": datetime.now().isoformat(),
            "ttl": ttl_hours
        }


# ═══════════════════════════════════════════════════════════════════════════════
# CLINICAL TRIALS TOOL
# ═══════════════════════════════════════════════════════════════════════════════

class ClinicalTrialsTool(ResearchTool):
    """Fetch data from ClinicalTrials.gov API"""

    API_BASE = "https://clinicaltrials.gov/api/v2/studies"

    def __init__(self):
        super().__init__(
            name="Clinical Trials Analyzer",
            description="Fetch and analyze clinical trials from ClinicalTrials.gov"
        )

    def execute(self, molecule: str, indication: Optional[str] = None) -> Dict:
        """
        Search clinical trials on ClinicalTrials.gov.

        Args:
            molecule: Drug name to search
            indication: Disease indication (optional)

        Returns:
            The source result. Check `available` before reading the data:
            when the API cannot be reached, this reports the failure rather
            than returning an empty result that reads like "no trials exist".
        """

        cache_key = f"trials_{molecule}_{indication}"
        cached = self.get_cached(cache_key)
        if cached:
            return cached["data"]

        result = sources.fetch_clinical_trials(molecule, indication)

        # Only real results are cached; a transient outage should not be
        # served for the next 24 hours.
        if result.get("available"):
            self.cache_result(cache_key, result)

        return result


# ═══════════════════════════════════════════════════════════════════════════════
# PATENT TOOL
# ═══════════════════════════════════════════════════════════════════════════════

class PatentAnalysisTool(ResearchTool):
    """Analyze patent landscape"""

    def __init__(self):
        super().__init__(
            name="Patent Landscape Analyzer",
            description="Analyze patents, expiry dates, and freedom-to-operate"
        )

    def execute(self, molecule: str) -> Dict:
        """
        Report the patent landscape for a molecule.

        No free patent API is wired up, so this returns an unavailable
        result with the reason. It does not invent patent numbers, expiry
        dates or a freedom-to-operate score: in a generated report those are
        indistinguishable from real ones.

        Args:
            molecule: Drug/molecule name
        """
        return sources.fetch_patents(molecule)


# ═══════════════════════════════════════════════════════════════════════════════
# LITERATURE SEARCH TOOL
# ═══════════════════════════════════════════════════════════════════════════════

class LiteratureSearchTool(ResearchTool):
    """Search scientific literature"""

    PUBMED_BASE = "https://pubmed.ncbi.nlm.nih.gov/cgi-bin/api/pubmed"

    def __init__(self):
        super().__init__(
            name="Literature Search Engine",
            description="Search PubMed and scientific literature"
        )

    def execute(self, molecule: str, disease: Optional[str] = None, max_results: int = 20) -> Dict:
        """
        Search real publications through Europe PMC, which indexes PubMed.

        Args:
            molecule: Drug name
            disease: Disease of interest
            max_results: Max papers to return

        Returns:
            The source result; check `available` before reading `papers`.
        """

        cache_key = f"literature_{molecule}_{disease}_{max_results}"
        cached = self.get_cached(cache_key)
        if cached:
            return cached["data"]

        result = sources.fetch_literature(molecule, disease, max_results)

        if result.get("available"):
            self.cache_result(cache_key, result)

        return result


# ═══════════════════════════════════════════════════════════════════════════════
# MARKET INTELLIGENCE TOOL
# ═══════════════════════════════════════════════════════════════════════════════

class MarketIntelligenceTool(ResearchTool):
    """Analyze market opportunities"""

    def __init__(self):
        super().__init__(
            name="Market Intelligence Analyzer",
            description="Analyze market size, competition, and trends"
        )

    def execute(self, molecule: str, indication: Optional[str] = None) -> Dict:
        """
        Report market size, growth and competitors.

        Commercial pharmaceutical market data is licensed, and none is
        configured here, so this returns an unavailable result rather than
        a plausible-looking market size.

        Args:
            molecule: Drug name
            indication: Target indication
        """
        return sources.fetch_market_data(molecule, indication)


# ═══════════════════════════════════════════════════════════════════════════════
# REPURPOSING OPPORTUNITY ANALYZER
# ═══════════════════════════════════════════════════════════════════════════════

class RepurposingOpportunityTool(ResearchTool):
    """Identify drug repurposing opportunities"""

    def __init__(self):
        super().__init__(
            name="Repurposing Opportunity Analyzer",
            description="Identify novel indications and repurposing opportunities"
        )

    def execute(self, molecule: str, mechanism: Optional[str] = None) -> Dict:
        """
        Find indications this molecule is already being trialled for.

        The candidates are counted from the conditions listed on real
        ClinicalTrials.gov records, so each one is traceable to the trials
        that produced it. There is no opportunity score: ranking an
        indication by "market potential" needs market data, which is not
        available here, and a number invented for it would look like a
        finding.

        Args:
            molecule: Drug name
            mechanism: Known mechanism of action, recorded in the result for
                context; it does not affect the counts.
        """

        cache_key = f"repurposing_{molecule}"
        cached = self.get_cached(cache_key)
        if cached:
            return cached["data"]

        trials_result = sources.fetch_clinical_trials(molecule, page_size=200)

        if not trials_result.get("available"):
            return sources.unavailable(
                "Repurposing candidates",
                "Candidates are derived from clinical trial records, and the "
                f"trial lookup failed: {trials_result.get('reason')}",
            )

        trials = trials_result.get("trials", [])

        # Count how many retrieved trials list each condition, and keep the
        # trials behind each count so a reader can check it.
        by_condition: Dict[str, Dict] = {}
        for trial in trials:
            for condition in trial.get("conditions", []):
                entry = by_condition.setdefault(
                    condition.strip(),
                    {"indication": condition.strip(), "trial_count": 0, "phases": set(), "example_trials": []},
                )
                entry["trial_count"] += 1
                for phase in trial.get("all_phases") or []:
                    entry["phases"].add(phase)
                if len(entry["example_trials"]) < 3:
                    entry["example_trials"].append(
                        {"trial_id": trial.get("trial_id"), "status": trial.get("status"), "url": trial.get("url")}
                    )

        candidates = []
        for entry in by_condition.values():
            entry["phases"] = sorted(entry["phases"])
            candidates.append(entry)
        candidates.sort(key=lambda item: item["trial_count"], reverse=True)

        result = sources.available(
            "ClinicalTrials.gov API v2 (conditions from retrieved trials)",
            {
                "molecule": molecule,
                "mechanism": mechanism,
                "trials_examined": len(trials),
                "total_indications": len(candidates),
                "candidates": candidates,
                "methodology": (
                    "Conditions counted across the clinical trial records retrieved "
                    "for this molecule. A high count means the molecule is widely "
                    "trialled for that condition, not that repurposing will succeed. "
                    "No market or competitive weighting is applied, because no "
                    "market data source is configured."
                ),
            },
            query_url=trials_result.get("query_url"),
        )

        self.cache_result(cache_key, result)
        return result


# ═══════════════════════════════════════════════════════════════════════════════
# REGULATORY INTELLIGENCE TOOL
# ═══════════════════════════════════════════════════════════════════════════════

class RegulatoryIntelligenceTool(ResearchTool):
    """Analyze regulatory landscape"""

    def __init__(self):
        super().__init__(
            name="Regulatory Intelligence Engine",
            description="Analyze regulatory pathways and approvals"
        )

    def execute(self, molecule: str, indication: str, region: str = "US") -> Dict:
        """
        Look up approved US labelling through openFDA.

        Reports what the published label says. Regulatory pathways and
        expected timelines are not reported: those are case-by-case
        judgements, and the stock list that used to be returned here read
        like a finding about this specific molecule when it was not.

        Args:
            molecule: Drug name
            indication: Target indication
            region: Geographic region; only "US" is supported
        """

        if region.upper() != "US":
            return sources.unavailable(
                "Regulatory data",
                f"Only US labelling is available (openFDA). No source is configured for {region}.",
            )

        cache_key = f"regulatory_{molecule}_{indication}"
        cached = self.get_cached(cache_key)
        if cached:
            return cached["data"]

        result = sources.fetch_regulatory(molecule, indication)

        if result.get("available"):
            self.cache_result(cache_key, result)

        return result


# ═══════════════════════════════════════════════════════════════════════════════
# TOOL REGISTRY & MANAGER
# ═══════════════════════════════════════════════════════════════════════════════

class ToolManager:
    """Central manager for all research tools"""

    def __init__(self):
        self.tools = {
            "clinical_trials": ClinicalTrialsTool(),
            "patents": PatentAnalysisTool(),
            "literature": LiteratureSearchTool(),
            "market": MarketIntelligenceTool(),
            "repurposing": RepurposingOpportunityTool(),
            "regulatory": RegulatoryIntelligenceTool()
        }

    def get_tool(self, tool_name: str) -> Optional[ResearchTool]:
        """Get a specific tool"""
        return self.tools.get(tool_name)

    def list_tools(self) -> List[Dict]:
        """List all available tools"""
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "key": key
            }
            for key, tool in self.tools.items()
        ]

    def execute_tool(self, tool_name: str, **kwargs) -> Dict:
        """Execute a tool"""
        tool = self.get_tool(tool_name)
        if not tool:
            return {"error": f"Tool {tool_name} not found"}

        try:
            return tool.execute(**kwargs)
        except Exception as e:
            logger.error(f"Tool execution error: {str(e)}")
            return {"error": str(e)}


# ═══════════════════════════════════════════════════════════════════════════════
# EVIDENCE SCORING SYSTEM
# ═══════════════════════════════════════════════════════════════════════════════

class EvidenceScorer:
    """Score opportunities based on multiple evidence sources"""

    @staticmethod
    def score_repurposing_opportunity(
        market_score: float,
        clinical_score: float,
        patent_score: float,
        regulatory_score: float
    ) -> float:
        """
        Calculate overall opportunity score
        Uses weighted average of sub-scores
        """
        weights = {
            "market": 0.25,
            "clinical": 0.35,
            "patent": 0.25,
            "regulatory": 0.15
        }

        overall_score = (
            market_score * weights["market"] +
            clinical_score * weights["clinical"] +
            patent_score * weights["patent"] +
            regulatory_score * weights["regulatory"]
        )

        return round(overall_score, 3)

    @staticmethod
    def generate_confidence_range(score: float) -> Dict:
        """Generate confidence intervals"""
        return {
            "score": score,
            "lower_bound": max(0, score - 0.1),
            "upper_bound": min(1, score + 0.1),
            "confidence_level": "High" if score > 0.8 else "Medium" if score > 0.6 else "Low"
        }


if __name__ == "__main__":
    # Demo tool usage
    manager = ToolManager()

    print("Available Tools:")
    for tool in manager.list_tools():
        print(f"  - {tool['name']}: {tool['description']}")

    print("\n" + "="*80)
    print("Tool Demo: Clinical Trials Search")
    print("="*80)

    trials_tool = manager.get_tool("clinical_trials")
    result = trials_tool.execute(molecule="Metformin", indication="Type 2 Diabetes")
    print(f"Found {result['total_found']} trials")

    print("\n" + "="*80)
    print("Tool Demo: Repurposing Analysis")
    print("="*80)

    repurposing_tool = manager.get_tool("repurposing")
    opportunities = repurposing_tool.execute(molecule="Aspirin")
    print(f"Found {opportunities['total_opportunities']} opportunities")
