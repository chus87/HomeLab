from __future__ import annotations

import argparse
import shlex

from .command_registry import command_specs
from .errors import ValidationError


def _tokens_for_spec() -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for spec in command_specs():
        parser = argparse.ArgumentParser(add_help=False)
        spec.configure_parser(parser)
        tokens: set[str] = set()
        for action in parser._actions:
            tokens.update(action.option_strings)
            if isinstance(action, argparse._SubParsersAction):
                tokens.update(action.choices)
        result[spec.name] = tuple(sorted(tokens))
    return result


def generate_completion(shell: str) -> str:
    commands = tuple(spec.name for spec in command_specs())
    options = _tokens_for_spec()
    if shell == "bash":
        cases = "\n".join(
            f"      {name}) COMPREPLY=( $(compgen -W {shlex.quote(' '.join(tokens))} -- \"$cur\") ) ;;"
            for name, tokens in options.items()
        )
        return f'''_homelab_complete() {{
  local cur prev command
  COMPREPLY=()
  cur="${{COMP_WORDS[COMP_CWORD]}}"
  prev="${{COMP_WORDS[COMP_CWORD-1]}}"
  command="${{COMP_WORDS[1]}}"
  if [[ $COMP_CWORD -eq 1 ]]; then
    COMPREPLY=( $(compgen -W {shlex.quote(' '.join(commands))} -- "$cur") )
    return
  fi
  case "$command" in
{cases}
  esac
}}
complete -F _homelab_complete homelab
'''
    if shell == "zsh":
        descriptions = " ".join(
            shlex.quote(f"{spec.name}:{spec.description}") for spec in command_specs()
        )
        return f'''#compdef homelab
_homelab() {{
  local -a commands
  commands=({descriptions})
  _describe 'comando' commands
}}
_homelab "$@"
'''
    if shell == "fish":
        lines = ["complete -c homelab -f"]
        for spec in command_specs():
            lines.append(
                "complete -c homelab -n '__fish_use_subcommand' "
                f"-a {shlex.quote(spec.name)} -d {shlex.quote(spec.description)}"
            )
            for token in options[spec.name]:
                if token.startswith("--"):
                    lines.append(
                        "complete -c homelab "
                        f"-n '__fish_seen_subcommand_from {spec.name}' -l {token[2:]}"
                    )
        return "\n".join(lines) + "\n"
    raise ValidationError(f"Shell de autocompletado desconocida: {shell}")
