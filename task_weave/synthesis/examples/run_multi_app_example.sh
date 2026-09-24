#!/bin/bash
# Multi-app task synthesis example workflow
#
# This script demonstrates the complete pipeline from single-app tasks to multi-app tasks.

set -e

echo "=== Multi-App Task Synthesis Example ==="
echo ""

# Configuration. Keep output outside the repository.
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../.." && pwd)
SYNTHESIS_DIR="$ROOT/task_weave/synthesis"
OUTPUT_BASE="${OUTPUT_BASE:?set OUTPUT_BASE to an external artifact directory}"
KIMI_API_KEY="${KIMI_API_KEY:-}"

if [ -z "$KIMI_API_KEY" ]; then
    echo "Error: KIMI_API_KEY environment variable not set"
    echo "Export it first: export KIMI_API_KEY='your-key-here'"
    exit 1
fi

# Step 1: Generate single-app tasks (if needed)
echo "Step 1: Checking for single-app tasks..."
echo ""

BLENDER_TASKS="$OUTPUT_BASE/single_app/blender_tasks"
GIMP_TASKS="$OUTPUT_BASE/single_app/gimp_tasks"
LIBREOFFICE_TASKS="$OUTPUT_BASE/single_app/libreoffice_tasks"

# Check if single-app tasks exist
if [ ! -d "$BLENDER_TASKS" ] || [ ! -d "$GIMP_TASKS" ]; then
    echo "Single-app tasks not found. You need to generate them first:"
    echo ""
    echo "  # Generate Blender tasks"
    echo "  python $SYNTHESIS_DIR/runners/run_file_based.py \\"
    echo "    --config $SYNTHESIS_DIR/config_blender.yaml \\"
    echo "    --output-dir $BLENDER_TASKS"
    echo ""
    echo "  # Generate GIMP tasks"
    echo "  python $SYNTHESIS_DIR/runners/run_file_based.py \\"
    echo "    --config $SYNTHESIS_DIR/config_gimp.yaml \\"
    echo "    --output-dir $GIMP_TASKS"
    echo ""
    echo "  # Generate LibreOffice tasks (optional)"
    echo "  python $SYNTHESIS_DIR/runners/run_file_based.py \\"
    echo "    --config $SYNTHESIS_DIR/config_libreoffice.yaml \\"
    echo "    --output-dir $LIBREOFFICE_TASKS"
    echo ""
    echo "Then run this script again."
    exit 1
fi

echo "✓ Single-app tasks found"
echo "  Blender: $BLENDER_TASKS"
echo "  GIMP: $GIMP_TASKS"
[ -d "$LIBREOFFICE_TASKS" ] && echo "  LibreOffice: $LIBREOFFICE_TASKS"
echo ""

# Step 2: Generate multi-app tasks
echo "Step 2: Generating multi-app tasks..."
echo ""

MULTI_APP_OUTPUT="$OUTPUT_BASE/multi_app_tasks"

INPUT_DIRS="$BLENDER_TASKS $GIMP_TASKS"
[ -d "$LIBREOFFICE_TASKS" ] && INPUT_DIRS="$INPUT_DIRS $LIBREOFFICE_TASKS"

python $SYNTHESIS_DIR/runners/run_multi_app_synthesis.py \
    --input-dirs $INPUT_DIRS \
    --output-dir "$MULTI_APP_OUTPUT" \
    --min-tasks 10 \
    --max-tasks 20 \
    --model kimi-k2-5 \
    --api-key "$KIMI_API_KEY" \
    --base-url "https://dashscope.aliyuncs.com/compatible-mode/v1" \
    --temperature 0.7 \
    --min-feasibility 0.6

echo ""
echo "✓ Multi-app tasks generated"
echo ""

# Step 3: Review results
echo "Step 3: Reviewing results..."
echo ""

if [ -f "$MULTI_APP_OUTPUT/multi_app_summary.json" ]; then
    echo "Summary:"
    cat "$MULTI_APP_OUTPUT/multi_app_summary.json" | python -m json.tool
    echo ""
fi

# Count tasks
TASK_COUNT=$(find "$MULTI_APP_OUTPUT" -maxdepth 1 -type d -name "*-*-*-*-*" | wc -l)
echo "Total tasks generated: $TASK_COUNT"
echo ""

# Show sample task
SAMPLE_TASK=$(find "$MULTI_APP_OUTPUT" -maxdepth 1 -type d -name "*-*-*-*-*" | head -1)
if [ -n "$SAMPLE_TASK" ]; then
    echo "Sample task: $(basename $SAMPLE_TASK)"
    echo ""
    if [ -f "$SAMPLE_TASK/task_package.json" ]; then
        echo "Instruction:"
        cat "$SAMPLE_TASK/task_package.json" | python -c "import sys, json; print(json.load(sys.stdin)['instruction'])"
        echo ""
        echo "Apps:"
        cat "$SAMPLE_TASK/task_package.json" | python -c "import sys, json; print(' + '.join(json.load(sys.stdin)['related_apps']))"
        echo ""
        echo "Workflow type:"
        cat "$SAMPLE_TASK/task_package.json" | python -c "import sys, json; print(json.load(sys.stdin)['workflow_type'])"
        echo ""
        echo "Feasibility score:"
        cat "$SAMPLE_TASK/task_package.json" | python -c "import sys, json; print(json.load(sys.stdin)['feasibility_score'])"
        echo ""
    fi
fi

# Step 4: Next steps
echo "=== Next Steps ==="
echo ""
echo "1. Review generated tasks:"
echo "   cd $MULTI_APP_OUTPUT"
echo "   ls -la"
echo ""
echo "2. Materialize tasks to OSWorld format (TODO: implement):"
echo "   # Will need to implement materialize_multi_app_task()"
echo ""
echo "3. Verify task quality:"
echo "   python $SYNTHESIS_DIR/runners/run_verify_only.py \\"
echo "     --task-dir $MULTI_APP_OUTPUT/<task_id>"
echo ""
echo "4. Run rollout tests:"
echo "   python $SYNTHESIS_DIR/runners/run_rollout.py \\"
echo "     --task-dir $MULTI_APP_OUTPUT \\"
echo "     --config config_rollout.yaml"
echo ""

echo "✓ Done!"
