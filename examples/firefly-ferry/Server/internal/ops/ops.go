// Package ops lets the person who runs the server tell connected players that
// it is about to stop. The release package (grea server release-pack) runs it
// through hooks.notice before it stops the program.
package ops

import (
	"flag"
	"fmt"
	"net"
	"net/http"
	"net/url"
	"strconv"
	"time"

	"google.golang.org/protobuf/types/known/anypb"
	"google.golang.org/protobuf/types/known/wrapperspb"

	v1 "github.com/konanw/GREA/tools/server-go/framework/api/serverv1"
	"github.com/konanw/GREA/tools/server-go/framework/config"
	"github.com/konanw/GREA/tools/server-go/framework/services/gateway"
)

const (
	// Topic of the push; its payload is the number of minutes left, 0 for now.
	Topic = "maintenance"

	path = "/ops/notice"
)

// Adapter answers the notice on the gateway's port, to this machine only.
type Adapter struct{ Game, Realm string }

func (a Adapter) Mount(mux *http.ServeMux, api *gateway.Service) {
	mux.HandleFunc(path, func(w http.ResponseWriter, r *http.Request) {
		host, _, _ := net.SplitHostPort(r.RemoteAddr)
		// A load balancer on the same machine also connects from loopback, but it says for whom.
		if ip := net.ParseIP(host); ip == nil || !ip.IsLoopback() || r.Header.Get("X-Forwarded-For") != "" {
			http.NotFound(w, r)
			return
		}
		minutes, err := strconv.ParseUint(r.URL.Query().Get("minutes"), 10, 16)
		if r.Method != http.MethodPost || err != nil {
			http.Error(w, "POST with minutes expected", http.StatusBadRequest)
			return
		}
		payload, _ := anypb.New(wrapperspb.UInt32(uint32(minutes)))
		sent, err := api.Push(r.Context(), &v1.PushRequest{Player: &v1.PlayerRef{GameId: a.Game, RealmId: a.Realm}, Topic: Topic, Payload: payload})
		if err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		fmt.Fprintln(w, sent.Accepted)
	})
}

// Notice is the command `server notice -config <file> -minutes <n>`, run beside the serving program.
func Notice(args []string) error {
	fs := flag.NewFlagSet("notice", flag.ContinueOnError)
	file := fs.String("config", "", "configuration file of the running server")
	minutes := fs.Uint("minutes", 0, "minutes until the server stops")
	if err := fs.Parse(args); err != nil {
		return err
	}
	c, err := config.Load(*file)
	if err != nil {
		return err
	}
	_, port, err := net.SplitHostPort(c.Gateway.Listen)
	if err != nil {
		return err
	}
	client := &http.Client{Timeout: 10 * time.Second, Transport: &http.Transport{}} // no proxy from the environment
	at := url.URL{Scheme: "http", Host: net.JoinHostPort("127.0.0.1", port), Path: path, RawQuery: url.Values{"minutes": {fmt.Sprint(*minutes)}}.Encode()}
	reply, err := client.Post(at.String(), "", nil)
	if err != nil {
		return err
	}
	defer reply.Body.Close()
	if reply.StatusCode != http.StatusOK {
		return fmt.Errorf("the server answered %s", reply.Status)
	}
	return nil
}
