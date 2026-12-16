"""
PHARMAREP MASTER
Advanced pharmaceutical intelligence and research analysis platform

Master implementation with LangChain orchestration


Author: AI Research Team
Date: December 2024
"""


import os
import json
import logging
from typing import Optional, List, Dict, Any
from datetime import datetime
from pathlib import Path
import uuid


# Core imports
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
import uvicorn


# LangChain for agents
from langchain_openai import ChatOpenAI


# Data processing
import pandas as pd
import numpy as np
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, PageBreak, Table, TableStyle
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors


# Vector DB for internal knowledge
from langchain_community.vectorstores import Chroma
from langchain.text_splitter import CharacterTextSplitter


# Config
from config import settings

# Data sources (real APIs; unavailable sources report themselves as such)
import pharma_ai_sources as sources


# Logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)



# ═══════════════════════════════════════════════════════════════════════════════
# DATA MODELS
# ═══════════════════════════════════════════════════════════════════════════════


class SearchQuery(BaseModel):
    """User search query model"""
    molecule_name: str
    query_type: str  # "unmet_needs", "clinical_trials", "repurposing", "patent_landscape"
    indication: Optional[str] = None
    geographic_focus: Optional[str] = None



class TaskResult(BaseModel):
    """Result from a worker agent"""
    agent_name: str
    status: str  # "completed", "pending", "error"
    data: Dict[str, Any]
    timestamp: str



class ResearchReport(BaseModel):
    """Final research report"""
    task_id: str
    molecule: str
    timestamp: str
    findings: Dict[str, Any]
    pdf_path: Optional[str] = None
    recommendations: List[str]



# ═══════════════════════════════════════════════════════════════════════════════
# ORCHESTRATOR (Master Agent Logic)
# ═══════════════════════════════════════════════════════════════════════════════


class PharmaOrchestrator:
    """Master orchestrator that coordinates all worker agents"""


    def __init__(self):
        self.llm = ChatOpenAI(
            model_name=settings.llm_model,
            api_key=settings.openai_api_key,
            temperature=settings.llm_temperature
        )
        self.results = {}
        self.task_history = []


    def decompose_query(self, query: SearchQuery) -> Dict[str, List[str]]:
        """Decompose user query into subtasks"""


        task_mapping = {
            "unmet_needs": [
                "patent_analysis",
                "clinical_trials_analysis",
                "scientific_literature",
                "market_analysis",
                "synthesis"
            ],
            "clinical_trials": [
                "clinical_trials_analysis",
                "scientific_literature",
                "synthesis"
            ],
            "repurposing": [
                "patent_analysis",
                "scientific_literature",
                "clinical_trials_analysis",
                "market_analysis",
                "synthesis"
            ],
            "patent_landscape": [
                "patent_analysis",
                "market_analysis",
                "synthesis"
            ]
        }


        tasks = task_mapping.get(query.query_type, task_mapping["unmet_needs"])


        return {
            "query_type": query.query_type,
            "molecule": query.molecule_name,
            "tasks": tasks,
            "priority": "high" if query.query_type == "patent_landscape" else "normal"
        }


    def execute_parallel_tasks(self, query: SearchQuery, task_plan: Dict) -> Dict[str, TaskResult]:
        """Run each agent's data fetch.

        Every agent returns real data from a public API, or a result marked
        unavailable with the reason. Nothing is generated to fill a gap.
        """

        results = {}
        logger.info(f"Executing tasks for {query.molecule_name}: {task_plan['tasks']}")

        agents = [
            (
                "market_analysis",
                "market",
                "Market Intelligence Agent",
                lambda: sources.fetch_market_data(query.molecule_name, query.indication),
            ),
            (
                "patent_analysis",
                "patents",
                "Patent Landscape Agent",
                lambda: sources.fetch_patents(query.molecule_name),
            ),
            (
                "clinical_trials_analysis",
                "clinical_trials",
                "Clinical Trials Agent",
                lambda: sources.fetch_clinical_trials(query.molecule_name, query.indication),
            ),
            (
                "scientific_literature",
                "literature",
                "Literature Agent",
                lambda: sources.fetch_literature(query.molecule_name, query.indication),
            ),
        ]

        for task_name, key, agent_name, fetch in agents:
            if task_name not in task_plan["tasks"]:
                continue

            try:
                data = fetch()
            except Exception as exc:  # a failing source is reported, not hidden
                logger.error("%s failed: %s", agent_name, exc)
                data = sources.unavailable(agent_name, f"Agent raised an error: {exc}")

            results[key] = TaskResult(
                agent_name=agent_name,
                status="completed" if data.get("available") else "unavailable",
                data=data,
                timestamp=datetime.now().isoformat(),
            )

        return results

    def synthesize_findings(self, query: SearchQuery, results: Dict[str, TaskResult]) -> Dict:
        """Build the findings from whatever real data came back.

        Sources that were unavailable are listed under `data_gaps`, so the
        report shows what is missing instead of papering over it.
        """

        synthesis = {
            "molecule": query.molecule_name,
            "analysis_type": query.query_type,
            "timestamp": datetime.now().isoformat(),
            "summary": f"Analysis of {query.molecule_name} from the sources available",
            "key_findings": [],
            "data_gaps": [],
            "sources": [],
            "opportunities": [],
            "risks": [],
            "recommendations": [],
        }

        for key, result in results.items():
            data = result.data

            if not data.get("available"):
                synthesis["data_gaps"].append(
                    {"agent": result.agent_name, "reason": data.get("reason", "No reason given")}
                )
                continue

            synthesis[key] = data
            synthesis["sources"].append(
                {
                    "agent": result.agent_name,
                    "source": data.get("source"),
                    "query_url": data.get("query_url"),
                    "retrieved_at": data.get("retrieved_at"),
                }
            )

        # Key findings quote only counts that came back from a real query.
        trials = synthesis.get("clinical_trials")
        if trials:
            total = trials.get("total_matching_registry")
            returned = trials.get("total_returned", 0)
            if total is not None:
                synthesis["key_findings"].append(
                    f"{total} trials on ClinicalTrials.gov match this intervention "
                    f"({returned} retrieved and summarised)."
                )
            by_phase = trials.get("trials_by_phase") or {}
            if by_phase:
                phases = ", ".join(f"{phase}: {count}" for phase, count in sorted(by_phase.items()))
                synthesis["key_findings"].append(f"Retrieved trials by phase - {phases}.")

        literature = synthesis.get("literature")
        if literature:
            total = literature.get("total_matching")
            if total is not None:
                synthesis["key_findings"].append(
                    f"{total} publications in Europe PMC match the query "
                    f"'{literature.get('search_query')}' "
                    f"({literature.get('total_returned', 0)} retrieved)."
                )

        if not synthesis["key_findings"]:
            synthesis["key_findings"].append(
                "No source returned data for this query. See the data gaps below."
            )

        # Next steps follow from the gaps rather than being a fixed list
        # printed whatever the query returned.
        recommendations = []
        if trials:
            recommendations.append(
                "Review the retrieved trials for indications outside the approved label."
            )
        if literature:
            recommendations.append(
                "Read the most recent publications listed for mechanisms worth following up."
            )
        for gap in synthesis["data_gaps"]:
            recommendations.append(f"Source still needed - {gap['agent']}: {gap['reason']}")

        synthesis["recommendations"] = recommendations or [
            "Configure at least one data source before relying on this report."
        ]

        return synthesis

    def generate_report(self, query: SearchQuery, synthesis: Dict) -> str:
        """Generate PDF report"""


        report_id = str(uuid.uuid4())[:8]
        report_filename = f"pharma_research_{query.molecule_name}_{report_id}.pdf"
        report_path = settings.reports_dir / report_filename


        # Create PDF
        doc = SimpleDocTemplate(str(report_path), pagesize=letter)
        elements = []
        styles = getSampleStyleSheet()


        # Header with branding
        elements.append(Paragraph(
            f"<b>💊 PharmaRep Master</b>",
            styles['Heading3']
        ))
        elements.append(Paragraph(
            f"<i>Advanced Pharmaceutical Intelligence Platform</i>",
            styles['Normal']
        ))
        elements.append(Spacer(1, 6))


        # Title
        title = Paragraph(
            f"<b>Advanced Pharmaceutical Intelligence Analysis: {query.molecule_name}</b>",
            styles['Heading1']
        )
        elements.append(title)
        elements.append(Spacer(1, 12))


        # Executive Summary
        elements.append(Paragraph("<b>Executive Summary</b>", styles['Heading2']))
        elements.append(Paragraph(synthesis["summary"], styles['BodyText']))
        elements.append(Spacer(1, 12))


        # Key Findings
        elements.append(Paragraph("<b>Key Findings</b>", styles['Heading2']))
        for finding in synthesis["key_findings"]:
            elements.append(Paragraph(f"• {finding}", styles['BodyText']))
        elements.append(Spacer(1, 12))


        # Opportunities
        if synthesis["opportunities"]:
            elements.append(Paragraph("<b>Opportunities</b>", styles['Heading2']))
            for opp in synthesis["opportunities"]:
                elements.append(Paragraph(f"• {opp}", styles['BodyText']))
            elements.append(Spacer(1, 12))


        # Risks
        if synthesis["risks"]:
            elements.append(Paragraph("<b>Risk Assessment</b>", styles['Heading2']))
            for risk in synthesis["risks"]:
                elements.append(Paragraph(f"⚠️ {risk}", styles['BodyText']))
            elements.append(Spacer(1, 12))


        # Recommendations
        # Data gaps: what could not be looked up, and why. This section is
        # printed before the recommendations so a reader sees the limits of
        # the report before acting on it.
        if synthesis.get("data_gaps"):
            elements.append(Paragraph("<b>Data Not Available</b>", styles['Heading2']))
            elements.append(Paragraph(
                "No figures are reported for the sources below. Nothing in this "
                "report is estimated or filled in for them.",
                styles['BodyText']
            ))
            elements.append(Spacer(1, 6))
            for gap in synthesis["data_gaps"]:
                elements.append(Paragraph(
                    f"• <b>{gap['agent']}</b>: {gap['reason']}", styles['BodyText']
                ))
            elements.append(Spacer(1, 12))

        # Sources actually queried, with the query URL so each figure above
        # can be checked.
        if synthesis.get("sources"):
            elements.append(Paragraph("<b>Sources</b>", styles['Heading2']))
            for src in synthesis["sources"]:
                line = f"• <b>{src['agent']}</b>: {src['source']}"
                if src.get("retrieved_at"):
                    line += f" (retrieved {src['retrieved_at']})"
                elements.append(Paragraph(line, styles['BodyText']))
                if src.get("query_url"):
                    elements.append(Paragraph(
                        f"<font size=7>{src['query_url']}</font>", styles['BodyText']
                    ))
            elements.append(Spacer(1, 12))

        elements.append(Paragraph("<b>Recommendations</b>", styles['Heading2']))
        for i, rec in enumerate(synthesis["recommendations"], 1):
            elements.append(Paragraph(f"{i}. {rec}", styles['BodyText']))


        # Footer with branding
        elements.append(Spacer(1, 24))
        elements.append(Paragraph(
            f"<i>Report generated by PharmaRep Master: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</i>",
            styles['Normal']
        ))
        elements.append(Paragraph(
            f"<i>© 2024 PharmaRep Master - Advanced Pharmaceutical Intelligence Platform</i>",
            styles['Normal']
        ))


        # Build PDF
        doc.build(elements)
        logger.info(f"PDF report generated: {report_path}")


        return str(report_path)


    async def process_query(self, query: SearchQuery) -> ResearchReport:
        """Main orchestration method"""


        task_id = str(uuid.uuid4())
        logger.info(f"Processing query {task_id}: {query.molecule_name}")


        # Step 1: Decompose query
        task_plan = self.decompose_query(query)
        logger.info(f"Task plan: {task_plan}")


        # Step 2: Execute parallel tasks
        results = self.execute_parallel_tasks(query, task_plan)
        logger.info(f"Completed {len(results)} agent tasks")


        # Step 3: Synthesize findings
        synthesis = self.synthesize_findings(query, results)


        # Step 4: Generate report
        pdf_path = self.generate_report(query, synthesis)


        # Create final report object
        report = ResearchReport(
            task_id=task_id,
            molecule=query.molecule_name,
            timestamp=datetime.now().isoformat(),
            findings=synthesis,
            pdf_path=pdf_path,
            recommendations=synthesis["recommendations"]
        )


        self.results[task_id] = report
        logger.info(f"Query processing completed: {task_id}")


        return report



# ═══════════════════════════════════════════════════════════════════════════════
# FASTAPI APPLICATION
# ═══════════════════════════════════════════════════════════════════════════════


app = FastAPI(
    title="PharmaRep Master",
    description="Advanced pharmaceutical intelligence and research analysis platform",
    version="1.0.0"
)


orchestrator = PharmaOrchestrator()



@app.get("/")
async def health_check():
    """Health check endpoint"""
    return {
        "status": "healthy",
        "service": "PharmaRep Master",
        "timestamp": datetime.now().isoformat()
    }



@app.post("/search")
async def search_innovation_opportunities(query: SearchQuery) -> Dict:
    """
    Main search endpoint for pharma innovation analysis


    Example queries:
    - Find unmet needs for a molecule
    - Analyze clinical trial landscape
    - Evaluate repurposing opportunities
    - Assess patent landscape
    """


    try:
        logger.info(f"Received query: {query.molecule_name}")


        # Process query through orchestrator
        report = await orchestrator.process_query(query)


        return {
            "task_id": report.task_id,
            "molecule": report.molecule,
            "status": "completed",
            "findings": report.findings,
            "pdf_url": f"/reports/{Path(report.pdf_path).name}",
            "recommendations": report.recommendations,
            "timestamp": report.timestamp
        }


    except Exception as e:
        logger.error(f"Error processing query: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))



@app.get("/task/{task_id}")
async def get_task_status(task_id: str) -> Dict:
    """Get status of a specific analysis task"""


    if task_id in orchestrator.results:
        report = orchestrator.results[task_id]
        return {
            "task_id": task_id,
            "status": "completed",
            "molecule": report.molecule,
            "pdf_url": f"/reports/{Path(report.pdf_path).name}" if report.pdf_path else None
        }


    raise HTTPException(status_code=404, detail=f"Task {task_id} not found")



@app.get("/reports/{filename}")
async def download_report(filename: str):
    """Download a generated report PDF"""


    file_path = settings.reports_dir / filename
    if file_path.exists():
        return file_path


    raise HTTPException(status_code=404, detail=f"Report {filename} not found")



if __name__ == "__main__":
    print("\n" + "="*80)
    print("PHARMAREP MASTER")
    print("="*80)
    print("\n🚀 Starting Uvicorn server...")
    print("📍 API Documentation: http://localhost:8000/docs")
    print("🔍 Try queries at: http://localhost:8000/search")
    print("\n" + "="*80 + "\n")


    uvicorn.run(app, host=settings.api_host, port=settings.api_port)
