"""herdr-burn command-line entry point.

    herdr-burn setup           one-command install: wire the statusLine reporter
                               AND add the $burn sidebar row to herdr (validated +
                               reloaded). No manual TOML editing.
    herdr-burn teardown        reverse setup (restore settings.json, remove $burn)
    herdr-burn doctor          diagnose the install and print what's wrong
    herdr-burn toggle <key>    flip a boolean badge setting (e.g. show_context_pct)
    herdr-burn set <key> <val> set any badge setting (e.g. set plan_limit_tokens 200000)
    herdr-burn sidebar <on|off|toggle> <component>
                               flip a herdr sidebar component (e.g. sidebar toggle pane)
    herdr-burn                 open the settings page (default)
    herdr-burn --settings      open the settings page
    herdr-burn --config        alias for --settings
    herdr-burn --show          print the current herdr-burn config and exit
    herdr-burn --update-rates  refresh pricing/context in rates.json from a source
                               (LiteLLM feed if config.rates_source_url is set, else
                               the Anthropic Models API for context windows). The
                               only networked command; opt-in.
    herdr-burn --report        run the statusLine reporter (reads a JSON payload
                               on stdin); this is what Claude Code invokes

The `bin/herdr-burn` / `bin/herdr-burn.cmd` wrappers call this so you can type
`herdr-burn --settings` once `bin/` is on your PATH.
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import settings_tui  # noqa: E402


def _quick(cmd: str, rest) -> int:
    """One-shot config changes without opening the settings TUI."""
    import config

    if cmd == "toggle":
        if len(rest) != 1:
            print("usage: herdr-burn toggle <key>   (booleans: {})".format(
                ", ".join(config.BOOL_KEYS)))
            return 2
        key = rest[0]
        if key not in config.BOOL_KEYS:
            print("'{}' is not an on/off setting. Choices: {}".format(
                key, ", ".join(config.BOOL_KEYS)))
            return 1
        cfg = config.load_config()
        cfg[key] = not bool(cfg.get(key, config.DEFAULTS[key]))
        config.save_config(cfg)
        print("{} = {}  (applies on the next message)".format(key, cfg[key]))
        return 0

    if cmd == "set":
        import settings_tui

        if len(rest) != 2:
            print("usage: herdr-burn set <key> <value>")
            return 2
        key, value = rest[0], rest[1]
        if key not in config.DEFAULTS:
            print("unknown setting '{}'. See: herdr-burn --show".format(key))
            return 1
        ok, coerced, err = settings_tui._validate(key, value)
        if not ok:
            print("! {}".format(err))
            return 1
        cfg = config.load_config()
        cfg[key] = coerced
        if key == "mode":
            config.apply_mode_preset(cfg)
            print("(applied {} preset to the show_* toggles)".format(coerced))
        config.save_config(cfg)
        print("{} = {}  (applies on the next message)".format(key, coerced))
        return 0

    if cmd == "sidebar":
        import herdr_config as hc

        if len(rest) != 2 or rest[0] not in ("on", "off", "toggle"):
            print("usage: herdr-burn sidebar <on|off|toggle> <component>")
            print("components: {}".format(", ".join(hc.COMPONENT_IDS)))
            return 2
        action, comp = rest[0], rest[1]
        if comp not in hc.COMPONENT_IDS:
            print("unknown component '{}'. Choices: {}".format(
                comp, ", ".join(hc.COMPONENT_IDS)))
            return 1
        enabled = hc.read_enabled()
        present = comp in enabled
        if action == "on" and not present:
            enabled.append(comp)
        elif action == "off" and present:
            enabled.remove(comp)
        elif action == "toggle":
            enabled.remove(comp) if present else enabled.append(comp)
        print(hc.apply_and_reload(enabled))
        print("{}: {}".format(comp, "on" if comp in enabled else "off"))
        return 0

    return 2


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    args = argv[1:]

    subcommand = args[0] if args and not args[0].startswith("-") else None
    if subcommand in ("setup", "teardown", "doctor"):
        import onboard

        return getattr(onboard, subcommand)()
    if subcommand in ("set", "toggle", "sidebar"):
        return _quick(subcommand, args[1:])

    if "--report" in args:
        import report

        return report.main()
    if "--update-rates" in args:
        import config
        import refresh

        cfg = config.load_config()
        rates_path = cfg.get("pricing_table") or os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "pricing",
            "rates.json",
        )
        changed, message = refresh.update(rates_path, cfg)
        print(message)
        return 0 if changed or "no changes" in message else 1
    if "--show" in args:
        return settings_tui.main([argv[0], "--show"])
    # default, --settings, --config all open the settings page
    return settings_tui.main([argv[0]])


if __name__ == "__main__":
    sys.exit(main())
