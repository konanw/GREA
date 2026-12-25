package players

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"os"
	"strings"
	"sync"
	"time"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/anypb"

	clientv1 "github.com/konanw/GREA/tools/server-go/framework/api/clientv1"
	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/command"
	"github.com/konanw/GREA/tools/server-go/framework/kernel"
	"github.com/konanw/GREA/tools/server-go/framework/testkit"
)

// Wire is the link of a game on the framework's client protocol.
type Wire interface {
	// Execute runs a command that names no revision (KindSpec.RevisionFree).
	// A result that is not applied is counted as refused; it is no error.
	Execute(ctx context.Context, kind string, payload proto.Message) (*v1.CommandResult, error)
	// Change runs a command on the state the player saw last.
	Change(ctx context.Context, kind string, payload proto.Message) (*v1.CommandResult, error)
	// Read asks for a view and decodes it into the message. Nothing is decoded
	// and exists is false before the player's first command.
	Read(ctx context.Context, view string, query, into proto.Message) (exists bool, err error)
	// Pushes returns what the server sent by itself since the last call.
	Pushes() []*clientv1.Push
}

// Door says where and as whom players sign in. The two providers it takes
// exist only for development: a production configuration with one of them does
// not start (config.Validate), so these players cannot get into a live game.
type Door struct {
	// URL is the client address of the gateway.
	URL string
	// Provider is "companion", one secret for any account on a local server,
	// or "devtoken", a file with one line "<token> <account>" for each player.
	Provider       string
	CredentialFile string
	// Topics are the pushes the player listens to.
	Topics []string

	once   sync.Once
	tokens []string
	err    error
}

func (d *Door) load() error {
	d.once.Do(func() {
		if d.Provider != "companion" && d.Provider != "devtoken" {
			d.err = fmt.Errorf("players sign in with companion or devtoken, the providers of test servers, not %q", d.Provider)
			return
		}
		f, err := os.Open(d.CredentialFile)
		if err != nil {
			d.err = err
			return
		}
		defer f.Close()
		lines := bufio.NewScanner(f)
		for lines.Scan() {
			if line := strings.TrimSpace(lines.Text()); line != "" && !strings.HasPrefix(line, "#") {
				d.tokens = append(d.tokens, strings.Fields(line)[0])
			}
		}
		if d.err = lines.Err(); d.err == nil && len(d.tokens) == 0 {
			d.err = errors.New("the credential file is empty")
		}
	})
	return d.err
}

func (d *Door) credential(p *Player) (string, error) {
	if err := d.load(); err != nil {
		return "", err
	}
	if d.Provider == "companion" {
		return d.tokens[0], nil
	}
	if p.Number > len(d.tokens) {
		return "", fmt.Errorf("the credential file has %d players, player %d has no token", len(d.tokens), p.Number)
	}
	return d.tokens[p.Number-1], nil
}

// Connect signs the player in and opens the connection for pushes.
func (d *Door) Connect(ctx context.Context, p *Player) (Wire, error) {
	secret, err := d.credential(p)
	if err != nil {
		return nil, err
	}
	w := &online{client: testkit.NewClient(d.URL), player: p, topics: d.Topics}
	in := &clientv1.SignInReply{}
	began := time.Now()
	if err := w.client.Call(ctx, "SignIn", &clientv1.SignInRequest{Provider: d.Provider, Credential: secret, Account: p.Account}, in); err != nil {
		return nil, err
	}
	p.Took(time.Since(began))
	w.client.Token, w.config, w.id = in.AccessToken, in.ConfigVersion, in.PlayerId
	if w.id == "" {
		w.id = kernel.NewID()
		return w, nil // there is nothing to listen to before the first command
	}
	return w, w.listen(ctx)
}

// Close ends a link made by Connect.
func (d *Door) Close(link Wire) {
	w := link.(*online)
	w.mu.Lock()
	defer w.mu.Unlock()
	if w.socket != nil {
		_ = w.socket.Close()
	}
	w.client.HTTP.CloseIdleConnections()
}

type online struct {
	client *testkit.Client
	player *Player
	topics []string
	id     string
	config string

	revision uint64

	mu     sync.Mutex
	socket *testkit.Socket
	pushes []*clientv1.Push
	lost   error
}

const (
	tries     = 3
	tryAgain  = 500 * time.Millisecond
	silent    = 24 * time.Hour // the server ends a dead connection, not the reader
	maxPushes = 1000
)

func (w *online) listen(ctx context.Context) error {
	socket, err := w.client.Connect(ctx, w.id, w.topics...)
	if err != nil {
		return err
	}
	w.mu.Lock()
	w.socket = socket
	w.mu.Unlock()
	go func() {
		for {
			f, err := socket.Next(silent)
			w.mu.Lock()
			if err != nil {
				w.lost = fmt.Errorf("the connection was closed: %w", err)
				w.mu.Unlock()
				return
			}
			if push := f.GetPush(); push != nil && len(w.pushes) < maxPushes {
				w.pushes = append(w.pushes, push)
			}
			w.mu.Unlock()
		}
	}()
	return nil
}

func (w *online) Pushes() []*clientv1.Push {
	w.mu.Lock()
	defer w.mu.Unlock()
	out := w.pushes
	w.pushes = nil
	return out
}

func (w *online) alive() error {
	w.mu.Lock()
	defer w.mu.Unlock()
	return w.lost
}

// call asks again when nobody answered or the server was busy. A command keeps
// its operation id, so it runs once however often it is sent.
func (w *online) call(ctx context.Context, method string, in, out proto.Message) error {
	if err := w.alive(); err != nil {
		return err
	}
	for try := 1; ; try++ {
		began := time.Now()
		err := w.client.Call(ctx, method, in, out)
		w.player.Took(time.Since(began))
		if err == nil || ctx.Err() != nil || try == tries {
			return err
		}
		if code := testkit.Code(err); code != "" && code != "RESOURCE_EXHAUSTED" && code != "UNAVAILABLE" && code != "UNKNOWN" {
			return err
		} else if code != "" {
			w.player.Refused(method, code)
		}
		if !pause(ctx, jitter(tryAgain*time.Duration(try))) {
			return err
		}
	}
}

func (w *online) Execute(ctx context.Context, kind string, payload proto.Message) (*v1.CommandResult, error) {
	return w.run(ctx, kind, payload, nil)
}

func (w *online) Change(ctx context.Context, kind string, payload proto.Message) (*v1.CommandResult, error) {
	return w.run(ctx, kind, payload, &w.revision)
}

func (w *online) run(ctx context.Context, kind string, payload proto.Message, revision *uint64) (*v1.CommandResult, error) {
	packed, err := anypb.New(payload)
	if err != nil {
		return nil, err
	}
	c := &v1.Command{OperationId: kernel.NewID(), Kind: kind, ConfigVersion: w.config, Payload: packed}
	if revision != nil {
		c.ExpectedRevision = proto.Uint64(*revision)
	}
	out := &v1.CommandResult{}
	if err := w.call(ctx, "Execute", &clientv1.ExecuteRequest{PlayerId: w.id, Command: c}, out); err != nil {
		return nil, err
	}
	w.revision = settle(w.player, kind, out, w.revision)
	if w.socket == nil && out.Outcome == v1.Outcome_OUTCOME_COMMITTED {
		return out, w.listen(ctx)
	}
	return out, nil
}

// settle counts a refusal and returns the revision the player knows now.
func settle(p *Player, kind string, r *v1.CommandResult, known uint64) uint64 {
	if r.Code != command.Applied && r.Code != command.AlreadyApplied {
		p.Refused(kind, r.Code)
	}
	return max(known, r.Revision)
}

func (w *online) Read(ctx context.Context, view string, query, into proto.Message) (bool, error) {
	if w.socket == nil {
		return false, w.alive() // no command yet, so there is no player to read
	}
	q := &clientv1.ReadRequest{PlayerId: w.id, Kind: view}
	if query != nil {
		var err error
		if q.Payload, err = anypb.New(query); err != nil {
			return false, err
		}
	}
	out := &v1.ReadReply{}
	if err := w.call(ctx, "Read", q, out); err != nil {
		return false, err
	}
	return reveal(out, into, &w.revision)
}

func reveal(r *v1.ReadReply, into proto.Message, revision *uint64) (bool, error) {
	*revision = max(*revision, r.Revision)
	if !r.Exists || r.View == nil {
		return r.Exists, nil
	}
	return true, r.View.UnmarshalTo(into)
}
