# Productivity Aids

A collection of reusable tools and utilities for technical documentation and analysis workflows.

## Tools

### Lineage Graph

An interactive visualization tool for mapping and exploring data lineage across systems. Shows end-to-end connections from sources through transformations to consumers, with evidence tracking and searchable navigation.

**Location:** `lineage graph/`  
**Technology:** Python 3.9+  
**Purpose:** Generate interactive HTML graphs showing data flow, dependencies, and column-level mappings

See [`lineage graph/README.md`](lineage%20graph/README.md) for detailed usage.

### Root Cause Analysis Report Generator

A themeable HTML report renderer for creating structured investigation reports. Separates content (JSON model) from presentation (theme), making reports consistent and rebrandable.

**Location:** `reports/root-cause/`  
**Technology:** Node.js  
**Purpose:** Generate self-contained HTML reports from JSON models with custom branding

See [`reports/root-cause/README.md`](reports/root-cause/README.md) for detailed usage.

## Getting Started

Each tool is self-contained with its own documentation. Navigate to the respective directory and follow the README instructions.

## Requirements

- **Python 3.9+** (for lineage graph)
- **Node.js** (for RCA report generator)

## License

These tools are maintained for personal and professional productivity workflows.
