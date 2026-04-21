#!/usr/bin/env python3
"""
Diagnostic script to check why WRITE steps are not being executed.
This will analyze the orchestrator and runner to identify the issue.
"""
import json
import sys
from pathlib import Path

def main():
    project_root = Path("C:\\dev\\artemis")
    
    # Check if write_file tool exists and is properly imported
    tools_dir = project_root / "tools"
    orchestrator_dir = project_root / "orchestrator"
    agent_dir = project_root / "agent"
    
    issues = []
    
    # 1. Check write_file.py exists
    write_file_path = tools_dir / "write_file.py"
    if not write_file_path.exists():
        issues.append("write_file.py does not exist")
    else:
        print(f"✓ write_file.py exists at {write_file_path}")
    
    # 2. Check orchestrator imports
    orchestrator_path = orchestrator_dir / "orchestrator.py"
    if orchestrator_path.exists():
        content = orchestrator_path.read_text()
        if "write_file" not in content:
            issues.append("orchestrator does not import write_file")
        else:
            print("✓ orchestrator imports write_file")
        
        # Check _step_write implementation
        if "_step_write" in content:
            print("✓ _step_write method exists")
        else:
            issues.append("_step_write method not found")
    
    # 3. Check runner imports
    runner_path = agent_dir / "runner.py"
    if runner_path.exists():
        content = runner_path.read_text()
        if "write_file" not in content:
            issues.append("runner does not import write_file")
        else:
            print("✓ runner imports write_file")
    
    # 4. Check config for any restrictions
    config_path = project_root / "config.json"
    if config_path.exists():
        config = json.loads(config_path.read_text())
        if config.get("mcp", {}).get("servers"):
            print(f"⚠ MCP servers configured: {config['mcp']['servers']}")
        else:
            print("✓ No MCP servers configured (expected for local testing)")
    
    # 5. Summary
    print("\n" + "="*50)
    if issues:
        print(f"Found {len(issues)} potential issue(s):")
        for i, issue in enumerate(issues, 1):
            print(f"  {i}. {issue}")
    else:
        print("No obvious issues found. The problem may be in the plan generation (LLM not including WRITE steps).")
    
    return 0 if not issues else 1

if __name__ == "__main__":
    sys.exit(main())
