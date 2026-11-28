{
  description = "Private email-derived spend ledger";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  outputs = { nixpkgs, ... }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAll = nixpkgs.lib.genAttrs systems;
    in {
      packages = forAll (system:
        let
          pkgs = import nixpkgs { inherit system; };
          python = pkgs.python314.withPackages (p: with p; [ fastapi uvicorn sqlalchemy psycopg alembic ]);
          frontend = pkgs.buildNpmPackage {
            pname = "spend-ledger-frontend";
            version = "0.1.0";
            src = ./frontend;
            npmDepsHash = "sha256-8Q56t1liZ1e1cLqdxBb70kO3u8BMDPWhwY0+UMOorHE=";
            installPhase = ''
              runHook preInstall
              mkdir -p "$out"
              cp -r dist/. "$out/"
              runHook postInstall
            '';
          };
          api = pkgs.writeShellApplication {
            name = "spend-ledger";
            text = ''
              export PYTHONPATH=${./backend}
              export LEDGER_STATIC_DIR="''${LEDGER_STATIC_DIR:-${frontend}}"
              exec ${python}/bin/python -m uvicorn ledger.main:app --host "''${LEDGER_HOST:-127.0.0.1}" --port "''${LEDGER_PORT:-8000}" "$@"
            '';
          };
          migrate = pkgs.writeShellApplication {
            name = "spend-ledger-migrate";
            text = ''
              cd ${./backend}
              exec ${python}/bin/alembic "$@"
            '';
          };
        in { inherit api frontend migrate; default = api; });
    };
}
