# Concept note

## Executive summary

RAKSHAK is a local engineering review workspace for detailed project reports on national highways. It compares engineering claims across reports, schedules, drawings and estimates while retaining the original supporting records. Its output is a set of traceable observations for independent review.

## Problem and objectives

Reviewers must reconcile chainages, structure dimensions, technical requirements and tender quantities across long submissions with inconsistent formats. Evidence often lives several documents away from the value under review. The prototype aims to reduce source retrieval time, expose reproducible differences and make missing approval references visible.

## Approach

The workbench recognizes common highway document types, extracts text, tables and cached spreadsheet values, and stores raw and normalized claims together with provenance. Deterministic checks evaluate engineering comparisons, document-declared requirements, workbook arithmetic, revision changes and compatible quantities. The reviewer can inspect supporting pages and workbook cells, record a decision and export a PDF review record.

## Engineering innovation

The provenance graph links documents, revisions, claims, parameters, structures, calculations and downstream cost relationships. Quantity reconstruction calculates a fresh volume from supplied cross-sectional areas and actual station spacing, with measurement qualifications. Revision and integrity checks surface patterns such as changed quantities, overlapping scopes or missing approval references, and leave the final judgement to the reviewer.

## Architecture and stack

FastAPI and SQLAlchemy manage ingestion and review records. PostgreSQL is the Compose persistence option and SQLite supports the offline workstation. NetworkX processes provenance and dependency graphs. PyMuPDF and openpyxl extract PDFs and workbooks. Local OCR is optional. React and TypeScript provide the reviewer workspace and ReportLab generates the audit output.

## Intended application and impact

NHAI reviewers and domain specialists use the prototype during DPR appraisal to prioritize evidence checks and record what needs correction, clarification or verification. The NH-753B demo uses supplied material within the hackathon. An independent synthetic fixture demonstrates a known disagreement and arithmetic error. Review efficiency and generalization require further measurement across projects.

## Limitations

Engineering comparisons depend on comparable scope, units, revisions and source quality. Drawing text extraction requires manual geometry verification. Contract-declared checks cover selected requirements. Formal IRC and MoRTH applicability requires verified editions, source access and project metadata. Heuristic scores express prioritization, and all automated observations retain an independent review status.
