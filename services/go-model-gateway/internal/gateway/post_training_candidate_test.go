package gateway_test

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"path/filepath"
	"sync"
	"testing"

	"connectrpc.com/connect"

	"github.com/agentruntime/agent-runtime/libs/go-core/adapters/openaicompat"
	"github.com/agentruntime/agent-runtime/libs/go-core/dev/filesecrets"
	commonv1 "github.com/agentruntime/agent-runtime/proto/gen/go/agentruntime/common/v1"
	mg "github.com/agentruntime/agent-runtime/proto/gen/go/agentruntime/modelgateway/v1"
	"github.com/agentruntime/agent-runtime/proto/gen/go/agentruntime/modelgateway/v1/modelgatewayv1connect"
	"github.com/agentruntime/agent-runtime/services/go-model-gateway/internal/gateway"
	"github.com/agentruntime/agent-runtime/services/go-model-gateway/internal/profiles"
	"github.com/agentruntime/agent-runtime/services/go-model-gateway/internal/router"
)

func TestPostTrainingCandidateProfilesIsolatedToSysEvolution(t *testing.T) {
	repoRoot := filepath.Join("..", "..", "..", "..")
	profilesPath := filepath.Join(repoRoot, "deploy", "dev", "post-training-candidate-profiles.json")
	policiesPath := filepath.Join(repoRoot, "deploy", "dev", "post-training-tenant-policies.json")

	catalog, err := profiles.Load(profilesPath)
	if err != nil {
		t.Fatalf("load candidate profiles: %v", err)
	}
	allow := router.FileAllowlist{Path: policiesPath}

	var mu sync.Mutex
	var requestedModels []string
	vllmMock := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/v1/chat/completions" {
			http.NotFound(w, r)
			return
		}
		var req struct {
			Model string `json:"model"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil {
			http.Error(w, "bad json", http.StatusBadRequest)
			return
		}
		mu.Lock()
		requestedModels = append(requestedModels, req.Model)
		mu.Unlock()

		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"id": "chatcmpl-test",
			"choices": []map[string]any{{
				"index":         0,
				"finish_reason": "stop",
				"message": map[string]any{
					"role":    "assistant",
					"content": `{"verdict":{"verdict":"done","reason":"verified","done":{"deliver_node":"deliver"}},"completion":1.0,"state_update":{"facts":["ok"]}}`,
				},
			}},
			"usage": map[string]any{
				"prompt_tokens":     120,
				"completion_tokens": 32,
			},
		})
	}))
	defer vllmMock.Close()

	secretsPath := filepath.Join(t.TempDir(), "secrets.json")
	secrets, err := filesecrets.New(filesecrets.Options{Path: secretsPath})
	if err != nil {
		t.Fatalf("filesecrets: %v", err)
	}
	secrets.SeedSecret("", "model-provider/api-key", "EMPTY")
	provider, err := openaicompat.New(openaicompat.Options{
		BaseURL: vllmMock.URL + "/v1",
		Secrets: secrets,
		KeyName: "model-provider/api-key",
	})
	if err != nil {
		t.Fatalf("openaicompat: %v", err)
	}
	defer provider.Close()

	meter := &syncBuffer{}
	srv, err := gateway.New(gateway.Options{
		Provider: provider,
		Router:   router.New(catalog, allow),
		Meter:    meter,
		Retry:    testRetry,
	})
	if err != nil {
		t.Fatalf("gateway.New: %v", err)
	}

	mux := http.NewServeMux()
	path, handler := modelgatewayv1connect.NewModelGatewayServiceHandler(srv)
	mux.Handle(path, handler)
	protos := new(http.Protocols)
	protos.SetHTTP1(true)
	protos.SetUnencryptedHTTP2(true)
	ts := httptest.NewUnstartedServer(mux)
	ts.Config.Protocols = protos
	ts.Start()
	defer ts.Close()

	client := modelgatewayv1connect.NewModelGatewayServiceClient(ts.Client(), ts.URL, connect.WithGRPC())

	// 1. Default tenant t1 CANNOT reach cand-reviewer-qwen3-4b even with pinned_model_profile
	t1Call := call(commonv1.Role_ROLE_JUDGE)
	t1Call.PinnedModelProfile = "cand-reviewer-qwen3-4b"
	t1Resp, err := client.Generate(ctx, connect.NewRequest(&mg.GenerateRequest{
		Tenant:     tenant("t1"),
		Call:       t1Call,
		Generation: &mg.GenerateParams{Messages: []*mg.ChatMessage{{Role: mg.ChatRole_CHAT_ROLE_USER, Text: "review"}}},
	}))
	if err != nil {
		t.Fatalf("t1 request failed unexpectedly: %v", err)
	}
	if t1Resp.Msg.GetModel().GetModelProfileId() != "a6api/claude-sonnet-5-5@2026-10" {
		t.Fatalf("t1 escaped default allowlist: got %q", t1Resp.Msg.GetModel().GetModelProfileId())
	}

	// 2. sys-evolution tenant routes pinned candidate profiles directly to :18000 OpenAI-compat backend
	for _, tc := range []struct {
		profile   string
		wantModel string
	}{
		{"cand-reviewer-qwen3-4b", "cand-reviewer-qwen3-4b"},
		{"cand-reviewer-qwen3-8b", "cand-reviewer-qwen3-8b"},
	} {
		cc := call(commonv1.Role_ROLE_JUDGE)
		cc.PinnedModelProfile = tc.profile
		gen := say("review checkpoint")
		gen.OutputSchema = &commonv1.JsonPayload{Value: jsonValue(t, `{"type":"object","required":["verdict"],"properties":{"verdict":{"type":"object"}}}`)}
		resp, err := client.Generate(ctx, connect.NewRequest(&mg.GenerateRequest{
			Tenant:     tenant("sys-evolution"),
			Call:       cc,
			Generation: gen,
		}))
		if err != nil {
			t.Fatalf("sys-evolution %s failed: %v", tc.profile, err)
		}
		if resp.Msg.GetModel().GetModelProfileId() != tc.profile {
			t.Fatalf("expected profile %q, got %q", tc.profile, resp.Msg.GetModel().GetModelProfileId())
		}
		if resp.Msg.GetUsage().GetCostUsdMicros() != 0 {
			t.Fatalf("expected zero cost for local vLLM profile, got %d", resp.Msg.GetUsage().GetCostUsdMicros())
		}
		if resp.Msg.GetResult() == nil {
			t.Fatalf("expected structured result for %s", tc.profile)
		}
	}

	mu.Lock()
	defer mu.Unlock()
	if len(requestedModels) != 3 {
		t.Fatalf("expected 3 upstream requests, got %v", requestedModels)
	}
	if requestedModels[0] != "claude-sonnet-5-5" || requestedModels[1] != "cand-reviewer-qwen3-4b" || requestedModels[2] != "cand-reviewer-qwen3-8b" {
		t.Fatalf("unexpected upstream model sequence: %v", requestedModels)
	}
}
