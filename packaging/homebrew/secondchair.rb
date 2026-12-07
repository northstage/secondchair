class Secondchair < Formula
  desc "Local-first live assistant for calls and meetings"
  homepage "https://secondchair.northstage.io"
  url "https://github.com/northstage/secondchair/releases/download/v0.3.2/secondchair-0.3.2.tar.gz"
  sha256 "fef8613fdf9f303fd179d28a68614307e88c91de53d34fb70b549fc4abb3c1f2"
  license "Apache-2.0"

  depends_on arch: :arm64
  depends_on :macos
  depends_on "python@3.12"

  # The Python environment is created on first run, in the user's own data folder: Homebrew cannot relocate the
  # compiled wheels (mlx and friends) that pip puts into a keg, so the formula keeps only the source, the two
  # Swift helpers and a small launcher in the keg.
  def install
    system "swift", "build", "--disable-sandbox", "-c", "release", "--package-path", "native/tap"
    system "swift", "build", "--disable-sandbox", "-c", "release", "--package-path", "native/screen"
    libexec.install "native/tap/.build/release/secondchair-tap"
    libexec.install "native/screen/.build/release/secondchair-screen"
    (libexec/"src").install Dir["*"]
    (bin/"secondchair").write <<~SH
      #!/bin/bash
      set -e
      VENV="${XDG_DATA_HOME:-$HOME/.local/share}/secondchair/venv-#{version}"
      if [ ! -x "$VENV/bin/secondchair" ]; then
        echo "secondchair: first run, setting up its Python environment (a few minutes)" >&2
        "#{Formula["python@3.12"].opt_bin}/python3.12" -m venv "$VENV"
        "$VENV/bin/pip" install --quiet "#{libexec}/src[stt-mac]"
      fi
      export SECONDCHAIR_TAP="#{libexec}/secondchair-tap"
      export SECONDCHAIR_SCREEN="#{libexec}/secondchair-screen"
      exec "$VENV/bin/secondchair" "$@"
    SH
  end

  service do
    run [opt_bin/"secondchair", "serve", "--source", "tap", "--stt", "mlx", "--provider", "claude-cli", "--language", "en"]
    keep_alive true
    log_path var/"log/secondchair.log"
    error_log_path var/"log/secondchair.log"
  end

  def caveats
    <<~EOS
      Live answers use your own Claude login: run `claude` and type /login.
      Start it from your own desktop session, open http://127.0.0.1:8765, accept the
      consent dialog and press Start. Tell everyone on a call that it is transcribed.
    EOS
  end

  test do
    # The first run builds the Python environment (minutes, needs the network), so the test only checks the keg.
    assert_path_exists libexec/"secondchair-tap"
    assert_path_exists libexec/"secondchair-screen"
    assert_path_exists libexec/"src/pyproject.toml"
    assert_match "SECONDCHAIR_TAP", (bin/"secondchair").read
  end
end
