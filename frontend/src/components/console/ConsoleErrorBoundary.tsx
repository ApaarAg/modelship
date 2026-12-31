import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";
import { redactSensitiveTokenText } from "@/services/auth-store";

interface Props {
  children: ReactNode;
}

interface State {
  hasError: boolean;
  message: string;
}

export class ConsoleErrorBoundary extends Component<Props, State> {
  state: State = {
    hasError: false,
    message: "",
  };

  static getDerivedStateFromError(error: Error): State {
    const raw = error?.message || "Unexpected rendering failure inside ModelShip Console.";
    return {
      hasError: true,
      message: redactSensitiveTokenText(raw),
    };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo) {
    // Captured via React ErrorBoundary state without leaking credentials
  }

  handleRecover = () => {
    this.setState({ hasError: false, message: "" });
  };

  render() {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <div className="flex min-h-[320px] items-center justify-center p-6">
        <div
          role="alert"
          className="console-panel w-full max-w-[520px] border border-solid border-[#DC2626]/45 p-6"
        >
          <div className="flex items-start gap-3">
            <AlertTriangle className="mt-0.5 size-5 shrink-0 text-[#FCA5A5]" aria-hidden="true" />
            <div className="min-w-0 flex-1">
              <h2 className="font-gemunu text-[22px] leading-[26px] font-medium text-white">
                Console View Recovery
              </h2>
              <p className="mt-1.5 font-geist text-[13.5px] leading-[20px] text-white/70">
                {this.state.message}
              </p>
              <div className="mt-5 flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={this.handleRecover}
                  className="inline-flex h-[40px] cursor-pointer items-center gap-2 border border-solid border-cyan-400/55 bg-cyan-500/[0.12] px-4 font-geist text-[13px] font-medium text-cyan-200 hover:bg-cyan-500/[0.2]"
                >
                  <RotateCcw className="size-3.5" aria-hidden="true" />
                  <span>Retry View</span>
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  }
}
