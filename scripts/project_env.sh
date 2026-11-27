# Source this file from bash or zsh. Paths follow the thesis AGENTS.md contract.
if [ -n "${ZSH_VERSION:-}" ]; then
    _sfe_source="${(%):-%x}"
elif [ -n "${BASH_VERSION:-}" ]; then
    _sfe_source="${BASH_SOURCE[0]}"
else
    printf '%s\n' 'Source project_env.sh from bash or zsh.' >&2
    return 1
fi

_sfe_repo="$(cd -- "$(dirname -- "$_sfe_source")/.." && pwd)" || return 1
_sfe_project="$(cd -- "$_sfe_repo/../.." && pwd)" || return 1
if [ ! -f "$_sfe_project/AGENTS.md" ] || [ ! -x "$_sfe_project/.venv/bin/python" ]; then
    printf '%s\n' 'Project AGENTS.md or .venv/bin/python is missing. Prepare the project environment first.' >&2
    unset _sfe_source _sfe_repo _sfe_project
    return 1
fi

. "$_sfe_project/.venv/bin/activate"
export M2F_MODEL_DIR="$_sfe_project/models/mask2former-swin-tiny-ade-semantic"
export HF_HOME="$_sfe_project/models/huggingface-cache"
export TORCH_HOME="$_sfe_project/models/torch-cache"
export MPLCONFIGDIR="$_sfe_project/.venv/cache/matplotlib"
export PIP_CACHE_DIR="$_sfe_project/.venv/cache/pip"
export PYTHONNOUSERSITE=1
# Runtime defaults only; unset these two variables before downloading a model.
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1

unset _sfe_source _sfe_repo _sfe_project
