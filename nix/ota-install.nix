self:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  cfg = config.services.ota-install;
in
{
  options.services.ota-install = {
    enable = lib.mkEnableOption "the shared private iOS OTA install page";
    port = lib.mkOption {
      type = lib.types.port;
      default = 51633;
      description = "Loopback port for the managed install page.";
    };
    httpsPort = lib.mkOption {
      type = lib.types.port;
      default = 443;
      description = "HTTPS port for the private Tailscale Serve route.";
    };
    tailscale = lib.mkOption {
      type = lib.types.str;
      default = "tailscale";
      description = "Path to the host's Tailscale CLI.";
    };
    publishRoute = lib.mkEnableOption "routing the private /install path to the managed server";
  };

  config = lib.mkIf cfg.enable {
    home.packages = [ self.packages.${pkgs.stdenv.hostPlatform.system}.default ];
    launchd.agents.ota-install-managed = {
      enable = true;
      config = {
        Label = "ota-install.managed";
        ProgramArguments =
          [
            (lib.getExe self.packages.${pkgs.stdenv.hostPlatform.system}.default)
            "serve-managed"
            "--port"
            (toString cfg.port)
            "--https-port"
            (toString cfg.httpsPort)
            "--tailscale"
            cfg.tailscale
          ]
          ++ lib.optional cfg.publishRoute "--publish-route";
        EnvironmentVariables = {
          XDG_STATE_HOME = config.xdg.stateHome;
          PATH = "/run/current-system/sw/bin:/usr/bin:/bin";
        };
        StandardOutPath = "${config.xdg.stateHome}/ota-install-managed.log";
        StandardErrorPath = "${config.xdg.stateHome}/ota-install-managed.log";
        RunAtLoad = true;
        KeepAlive = true;
        ThrottleInterval = 10;
      };
    };
  };
}
