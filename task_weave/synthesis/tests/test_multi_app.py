"""Simple test for multi-app synthesis components.

Run with: python -m pytest synthesis/tests/test_multi_app.py
or: python synthesis/tests/test_multi_app.py
"""

import sys
from pathlib import Path

# Add parent to path
sys.path.insert(0, str(Path(__file__).parent.parent.parent))


def test_candidate_selection():
    """Test multi-app candidate selection logic."""
    from task_weave.synthesis.synthesize.multi_app_selection import (
        select_multi_app_candidates,
        _is_compatible_pair,
        _estimate_complexity,
    )

    # Mock task packages
    blender_tasks = [
        {
            "id": "blender_1",
            "related_apps": ["blender"],
            "instruction": "Render the scene from front view",
            "result_vm_path": "/home/user/render.png",
            "task_guidance": "Use bpy.ops.render.render()",
            "tool_chain": [{"name": "render_execute"}],
        },
        {
            "id": "blender_2",
            "related_apps": ["blender"],
            "instruction": "Add a cube to the scene",
            "result_vm_path": "/home/user/scene.blend",
            "task_guidance": "Use bpy.ops.mesh.primitive_cube_add()",
            "tool_chain": [{"name": "object_add"}],
        },
    ]

    gimp_tasks = [
        {
            "id": "gimp_1",
            "related_apps": ["gimp"],
            "instruction": "Apply sepia filter to the image",
            "result_vm_path": "/home/user/processed.png",
            "task_guidance": "Use gimp_filter_apply",
            "tool_chain": [{"name": "filter_apply"}],
        },
        {
            "id": "gimp_2",
            "related_apps": ["gimp"],
            "instruction": "Resize image to 1024x768",
            "result_vm_path": "/home/user/resized.png",
            "task_guidance": "Use gimp_image_resize",
            "tool_chain": [{"name": "image_resize"}],
        },
    ]

    task_pools = {
        "blender": blender_tasks,
        "gimp": gimp_tasks,
    }

    # Test compatibility check
    assert _is_compatible_pair(blender_tasks[0], gimp_tasks[0]) == True
    assert _is_compatible_pair(blender_tasks[0], blender_tasks[1]) == False  # Same app

    # Test complexity estimation
    complexity = _estimate_complexity(blender_tasks[0])
    assert complexity > 0

    # Test candidate selection
    candidates = select_multi_app_candidates(
        task_packages_by_app=task_pools,
        min_pairs=2,
        max_pairs=4,
        allow_3app=False,
    )

    assert len(candidates) >= 2
    assert len(candidates) <= 4
    assert all(len(combo) == 2 for combo in candidates)

    print(f"✓ test_candidate_selection passed: {len(candidates)} candidates")


def test_fusion_prompt_building():
    """Test LLM fusion prompt construction."""
    from task_weave.synthesis.synthesize.multi_app_fusion import _build_fusion_prompt

    task_a = {
        "id": "task_a",
        "related_apps": ["blender"],
        "instruction": "Render scene from camera view",
        "result_vm_path": "/home/user/render.png",
        "task_guidance": "Select camera, then render",
    }

    task_b = {
        "id": "task_b",
        "related_apps": ["gimp"],
        "instruction": "Apply color correction",
        "result_vm_path": "/home/user/corrected.png",
        "task_guidance": "Open image, adjust curves",
    }

    prompt = _build_fusion_prompt(task_a, task_b)

    # Check key elements are in prompt
    assert "blender" in prompt.lower()
    assert "gimp" in prompt.lower()
    assert "render" in prompt.lower()
    assert "color correction" in prompt.lower()
    assert "unified_instruction" in prompt
    assert "feasibility_score" in prompt

    print("✓ test_fusion_prompt_building passed")


def test_config_merging():
    """Test config step merging."""
    from task_weave.synthesis.synthesize.multi_app_fusion import _merge_config_steps

    task_a = {
        "light_setup_spec": {
            "pre_launch": [
                {"type": "download", "parameters": {"url": "http://example.com/file1.zip"}},
                {"type": "execute", "parameters": {"command": ["mkdir", "-p", "folder"]}},
                {"type": "launch", "parameters": {"command": "blender file.blend"}},
            ]
        }
    }

    task_b = {
        "light_setup_spec": {
            "pre_launch": [
                {"type": "download", "parameters": {"url": "http://example.com/file2.zip"}},
                {"type": "launch", "parameters": {"command": "gimp image.png"}},
            ]
        }
    }

    # Test parallel merge
    merged = _merge_config_steps(task_a, task_b, strategy="parallel")

    # Downloads should come first
    download_indices = [i for i, s in enumerate(merged) if s["type"] == "download"]
    launch_indices = [i for i, s in enumerate(merged) if s["type"] == "launch"]

    assert all(d < l for d in download_indices for l in launch_indices), "Downloads should come before launches"
    assert len(merged) == 5  # 2 downloads + 1 execute + 2 launches

    # Test sequential merge
    merged_seq = _merge_config_steps(task_a, task_b, strategy="sequential")
    assert len(merged_seq) == 5

    print("✓ test_config_merging passed")


def test_evaluator_merging():
    """Test evaluator merging."""
    from task_weave.synthesis.synthesize.multi_app_fusion import _merge_evaluators

    eval_a = {
        "func": "compare_image_files",
        "result": {"type": "vm_file", "path": "/home/user/output_a.png"},
        "expected": {"type": "cloud_file", "path": "http://gold_a.png"},
        "options": {"threshold": 0.9},
    }

    eval_b = {
        "func": "compare_text_file",
        "result": {"type": "vm_file", "path": "/home/user/output_b.txt"},
        "expected": {"type": "cloud_file", "path": "http://gold_b.txt"},
        "options": {"ignore_case": True},
    }

    task_a = {"evaluator": eval_a}
    task_b = {"evaluator": eval_b}

    merged = _merge_evaluators(task_a, task_b)

    # Should have list of functions
    assert isinstance(merged["func"], list)
    assert len(merged["func"]) == 2
    assert merged["conj"] == "and"
    assert len(merged["result"]) == 2
    assert len(merged["expected"]) == 2

    print("✓ test_evaluator_merging passed")


if __name__ == "__main__":
    print("Running multi-app synthesis tests...\n")

    test_candidate_selection()
    test_fusion_prompt_building()
    test_config_merging()
    test_evaluator_merging()

    print("\n✓ All tests passed!")
