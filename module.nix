# NixOS module for Kasseta.
#
#   programs.kasseta = {
#     enable = true;
#     users = [ "alice" ];     # who gets the player
#     online = true;           # Get Music (Internet Archive, Wikimedia Commons); false = fully offline
#   };
{ config, pkgs, lib, ... }:
let
  cfg = config.programs.kasseta;
  kasseta = pkgs.callPackage ./default.nix { };
  cond = type: operand: data: { inherit type operand data; sensitive = false; };
in
{
  options.programs.kasseta = {
    enable = lib.mkEnableOption "Kasseta, a sandboxed music player with a Plasma 6 panel widget";

    users = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [ ];
      example = [ "alice" ];
      description = "Users who get the player (it is added to their packages).";
    };

    online = lib.mkOption {
      type = lib.types.bool;
      default = true;
      description = ''
        Run the network helper service (kasseta-netd) used by "Get Music" to search and download from the
        Internet Archive and Wikimedia Commons. The player itself never has network access.
        false = no service at all, the player is offline only.
      '';
    };

    netUid = lib.mkOption {
      type = lib.types.int;
      default = 677;
      description = "uid of the kasseta-net system user that runs the network helper.";
    };

    opensnitchRule = lib.mkOption {
      type = lib.types.bool;
      default = config.services.opensnitch.enable;
      defaultText = lib.literalExpression "config.services.opensnitch.enable";
      description = "Add an OpenSnitch allow rule: only the helper's python, only as kasseta-net, only those hosts, port 443.";
    };

    package = lib.mkOption {
      type = lib.types.package;
      default = kasseta;
      defaultText = lib.literalExpression "pkgs.callPackage ./default.nix { }";
      description = "The Kasseta package.";
    };
  };

  config = lib.mkIf cfg.enable {
    # Group kasseta = may talk to the network helper socket.
    users.users = lib.genAttrs cfg.users (_: {
      packages = [ cfg.package ];
      extraGroups = lib.optional cfg.online "kasseta";
    }) // lib.optionalAttrs cfg.online {
      kasseta-net = {
        isSystemUser = true;
        uid = cfg.netUid;
        group = "kasseta-net";
        description = "Kasseta network helper (Internet Archive, Wikimedia Commons)";
      };
    };
    users.groups = lib.optionalAttrs cfg.online { kasseta = { }; kasseta-net = { }; };

    assertions = [
      {
        assertion = cfg.users != [ ];
        message = "programs.kasseta.users is empty: list the users who should get the player.";
      }
    ] ++ lib.optional cfg.online {
      assertion = lib.all (u: u.uid != cfg.netUid || u.name == "kasseta-net") (lib.attrValues config.users.users);
      message = "programs.kasseta.netUid ${toString cfg.netUid} is already used by another user.";
    };

    # Only root and group kasseta may write to the socket; the service starts on the first request.
    systemd.sockets.kasseta-netd = lib.mkIf cfg.online {
      description = "Kasseta network helper socket";
      wantedBy = [ "sockets.target" ];
      socketConfig = {
        ListenStream = "/run/kasseta/netd.sock";
        SocketUser = "root";
        SocketGroup = "kasseta";
        SocketMode = "0660";
        DirectoryMode = "0755";
      };
    };

    # The only Kasseta process with Internet access: own user, no home directories, no logins or tokens.
    # It uses the normal system route, so a VPN applies to it like to any other program.
    systemd.services.kasseta-netd = lib.mkIf cfg.online {
      description = "Kasseta: network helper (Internet Archive, Wikimedia Commons)";
      requires = [ "kasseta-netd.socket" ];
      after = [ "kasseta-netd.socket" "network.target" ];
      environment.SSL_CERT_FILE = config.security.pki.caBundle;
      serviceConfig = {
        ExecStart = "${cfg.package}/bin/kasseta-netd";
        User = "kasseta-net";
        Group = "kasseta-net";
        StateDirectory = "kasseta";
        StateDirectoryMode = "0700";
        UMask = "0077";
        NoNewPrivileges = true;
        CapabilityBoundingSet = "";
        AmbientCapabilities = "";
        PrivateTmp = true;
        PrivateDevices = true;
        PrivateIPC = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        ProtectProc = "invisible";
        ProcSubset = "pid";
        ProtectKernelTunables = true;
        ProtectKernelModules = true;
        ProtectKernelLogs = true;
        ProtectControlGroups = true;
        ProtectClock = true;
        ProtectHostname = true;
        RestrictNamespaces = true;
        RestrictRealtime = true;
        RestrictSUIDSGID = true;
        LockPersonality = true;
        MemoryDenyWriteExecute = true;
        RemoveIPC = true;
        SystemCallArchitectures = "native";
        SystemCallFilter = [ "@system-service" "~@privileged" ];
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" "AF_INET6" ];
        # never the local network or localhost, even if a site resolves to such an address
        IPAddressDeny = [ "localhost" "link-local" "multicast" "10.0.0.0/8" "172.16.0.0/12"
                          "192.168.0.0/16" "100.64.0.0/10" "fc00::/7" ];
        MemoryMax = "1G";
        TasksMax = 32;
      };
    };

    services.opensnitch.rules.kasseta-netd = lib.mkIf (cfg.online && cfg.opensnitchRule) {
      name = "kasseta-netd";
      enabled = true;
      action = "allow";
      duration = "always";
      operator = {
        type = "list";
        operand = "list";
        sensitive = false;
        data = "";
        list = [
          (cond "regexp" "process.path" "^${lib.strings.escapeRegex "${cfg.package.python}"}/bin/python3(\\.[0-9]+)?$")
          (cond "simple" "user.id" (toString cfg.netUid))
          (cond "regexp" "dest.host" "^(([a-z0-9-]+\\.)*archive\\.org|(commons|upload)\\.wikimedia\\.org)$")
          (cond "simple" "dest.port" "443")
        ];
      };
    };
  };
}
