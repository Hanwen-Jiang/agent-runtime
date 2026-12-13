package workspaceapi

import (
	"context"
	"errors"
	"regexp"
	"time"

	"connectrpc.com/connect"
	"google.golang.org/protobuf/types/known/timestamppb"

	"github.com/agentruntime/agent-runtime/libs/go-core/providererr"
	"github.com/agentruntime/agent-runtime/libs/go-core/providers/relational"
	commonv1 "github.com/agentruntime/agent-runtime/proto/gen/go/agentruntime/common/v1"
	workflowv1 "github.com/agentruntime/agent-runtime/proto/gen/go/agentruntime/workflow/v1"
	workspacev1 "github.com/agentruntime/agent-runtime/proto/gen/go/agentruntime/workspace/v1"
	"github.com/agentruntime/agent-runtime/services/go-task-service/internal/sandboxgrants"
	"github.com/agentruntime/agent-runtime/services/go-task-service/internal/taskapi"
)

var repoName = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`)

func (s *Server) AttachRepo(ctx context.Context, req *connect.Request[workspacev1.AttachRepoRequest]) (*connect.Response[workspacev1.AttachRepoResponse], error) {
	m := req.Msg
	r := m.GetRepo()
	if !repoName.MatchString(r.GetName()) {
		return nil, taskapi.ConnectError(invalid("invalid_repo_name", "仓库名格式不合法"))
	}
	if !repoName.MatchString(r.GetPath()) {
		return nil, taskapi.ConnectError(invalid("invalid_repo_path", "仓库路径必须是安全的单层目录名"))
	}
	if r.GetUrl() == "" {
		return nil, taskapi.ConnectError(invalid("invalid_repo_url", "要给仓库地址"))
	}
	if err := s.checkRepoURL(r.GetUrl()); err != nil {
		return nil, taskapi.ConnectError(err)
	}
	if err := checkRef("ref", r.GetRef()); err != nil {
		return nil, taskapi.ConnectError(err)
	}
	access := "read"
	switch r.GetAccess() {
	case workspacev1.RepoAccess_REPO_ACCESS_UNSPECIFIED, workspacev1.RepoAccess_REPO_ACCESS_READ:
	case workspacev1.RepoAccess_REPO_ACCESS_WRITE:
		access = "write"
	default:
		return nil, taskapi.ConnectError(invalid("invalid_repo_access", "仓库权限不合法"))
	}
	out := &workspacev1.AttachRepoResponse{}
	args := map[string]any{"repo": map[string]any{"name": r.GetName(), "url": r.GetUrl(), "ref": r.GetRef(), "path": r.GetPath(), "access": access, "primary": r.GetPrimary()}}
	if err := s.operate(ctx, req.Header(), "workspace_attach", m.GetTenantId(), m.GetWorkspaceId(), workflowv1.WorkspaceOperation_WORKSPACE_OPERATION_ATTACH_REPO, args, m.GetCredential(), out); err != nil {
		return nil, workspaceError(err)
	}
	return connect.NewResponse(out), nil
}
func (s *Server) DetachRepo(ctx context.Context, req *connect.Request[workspacev1.DetachRepoRequest]) (*connect.Response[workspacev1.DetachRepoResponse], error) {
	m := req.Msg
	if !repoName.MatchString(m.GetRepo()) {
		return nil, taskapi.ConnectError(invalid("invalid_repo_name", "要给仓库名"))
	}
	out := &workspacev1.DetachRepoResponse{}
	if err := s.operate(ctx, req.Header(), "workspace_detach", m.GetTenantId(), m.GetWorkspaceId(), workflowv1.WorkspaceOperation_WORKSPACE_OPERATION_DETACH_REPO, map[string]any{"repo": m.GetRepo(), "discard_changes": m.GetDiscardChanges()}, nil, out); err != nil {
		return nil, workspaceError(err)
	}
	return connect.NewResponse(out), nil
}

// ListRepos 只需要已提交的元数据。用同一条查询区分空的 multi、root 和不存在的工作区，
// 避免在挂载或删除并发时把两个时间点的状态拼起来。
func (s *Server) ListRepos(ctx context.Context, req *connect.Request[workspacev1.ListReposRequest]) (*connect.Response[workspacev1.ListReposResponse], error) {
	m := req.Msg
	ws := m.GetWorkspaceId()
	if ws == "" {
		return nil, taskapi.ConnectError(invalid("invalid_workspace", "要给 workspace_id"))
	}
	id, tenant, err := s.caller(ctx, req.Header(), "workspace_repos", m.GetTenantId(), ws)
	if err != nil {
		return nil, taskapi.ConnectError(err)
	}
	db, err := s.d.Store.Bind(tenant)
	if err != nil {
		return nil, taskapi.ConnectError(err)
	}
	out := &workspacev1.ListReposResponse{}
	err = db.Transaction(ctx, relational.TxOptions{ReadOnly: true}, func(ctx context.Context, tx relational.Tx) error {
		rows, err := tx.Query(ctx, `SELECT w.layout, r.name, r.url, r.ref, r.path, r.access,
			r.is_primary, r.head, r.branch, r.attached_at
			FROM workspaces w LEFT JOIN workspace_repos r ON w.workspace_id = r.workspace_id
			WHERE w.workspace_id = $1 AND w.state <> 'deleted' ORDER BY r.path`, ws)
		if err != nil {
			return err
		}
		if len(rows) == 0 {
			return providererr.New(providererr.NotFound, "workspace_not_found", "工作区不存在")
		}
		if rows[0]["layout"] != "multi" {
			return providererr.New(providererr.Conflict, "workspace_not_multi", "这个操作只适用于多仓库工作区")
		}
		for _, row := range rows {
			if row["name"] != nil {
				out.Repos = append(out.Repos, decodeRepo(row))
			}
		}
		return nil
	})
	if sandboxgrants.MissingTable(err) || missingColumn(err) {
		// Worker 负责迁移 213。旧库或新租户的 SQLite 库尚未迁移时沿用原路径。
		err = s.run(ctx, id, tenant, ws, workflowv1.WorkspaceOperation_WORKSPACE_OPERATION_LIST_REPOS, nil, nil, out)
	}
	if err != nil {
		return nil, workspaceError(err)
	}
	return connect.NewResponse(out), nil
}

// Sandbox's root-only read API has no repo selector; multi reads use the existing Worker operation.
func (s *Server) multiLayout(ctx context.Context, tenant *commonv1.TenantContext, ws string) bool {
	db, err := s.d.Store.Bind(tenant)
	if err != nil {
		return false
	}
	multi := false
	_ = db.Transaction(ctx, relational.TxOptions{ReadOnly: true}, func(ctx context.Context, tx relational.Tx) error {
		row, ok, err := tx.QueryOne(ctx, `SELECT layout FROM workspaces WHERE workspace_id = $1`, ws)
		if err == nil && ok {
			multi = row["layout"] == "multi"
		}
		return err
	})
	return multi
}

func decodeRepo(row relational.Row) *workspacev1.WorkspaceRepo {
	str := func(k string) string { v, _ := row[k].(string); return v }
	r := &workspacev1.WorkspaceRepo{Name: str("name"), Url: str("url"), Ref: str("ref"), Path: str("path"), Head: str("head"), Branch: str("branch"), Access: workspacev1.RepoAccess_REPO_ACCESS_READ}
	if str("access") == "write" {
		r.Access = workspacev1.RepoAccess_REPO_ACCESS_WRITE
	}
	r.Primary = row["is_primary"] == int64(1)
	if t, err := time.Parse(time.RFC3339Nano, str("attached_at")); err == nil {
		r.AttachedAt = timestamppb.New(t)
	}
	return r
}

func workspaceError(err error) error {
	converted := taskapi.ConnectError(err)
	var pe *providererr.Error
	if !errors.As(err, &pe) {
		return converted
	}
	var code connect.Code
	switch pe.Code {
	case "repo_dirty", "workspace_not_multi", "layout_mismatch", "primary_exists":
		code = connect.CodeFailedPrecondition
	case "max_repos", "max_bytes":
		code = connect.CodeResourceExhausted
	default:
		return converted
	}
	out := connect.NewError(code, pe)
	var ce *connect.Error
	if errors.As(converted, &ce) {
		for _, detail := range ce.Details() {
			out.AddDetail(detail)
		}
	}
	return out
}
