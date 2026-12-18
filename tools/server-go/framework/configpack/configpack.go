// Package configpack builds and loads game configuration bundles.
//
// Schema: protobuf. A game declares one root message whose fields are
// tables (`repeated Row`), annotated with grea.config.v1 options (audience,
// key, server-only fields, references, ranges). Data: one ProtoJSON array per
// table, <data>/<table field>.json, the single source edited by people
// (spreadsheets export to it). Build: strict parse, checks, then two
// deterministic binary bundles — server (everything) and client (server-only
// tables and fields removed) — and a manifest whose versions are the bundles'
// SHA-256. The server refuses commands whose config version differs from its
// client version, so both sides always run the same data.
package configpack

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"

	"google.golang.org/protobuf/encoding/protojson"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protodesc"
	"google.golang.org/protobuf/reflect/protoreflect"
	"google.golang.org/protobuf/reflect/protoregistry"
	"google.golang.org/protobuf/types/descriptorpb"
	"google.golang.org/protobuf/types/dynamicpb"

	configv1 "github.com/konanw/GREA/tools/server-go/framework/api/configv1"
)

// Manifest describes one build.
type Manifest struct {
	SchemaVersion int    `json:"schemaVersion"`
	Root          string `json:"root"`
	// ClientVersion is the version clients send and the server checks.
	ClientVersion string `json:"clientVersion"`
	// ServerVersion identifies the server bundle (operations, audit).
	ServerVersion string           `json:"serverVersion"`
	Tables        map[string]Table `json:"tables"`
}

type Table struct {
	Rows     int    `json:"rows"`
	Audience string `json:"audience"`
	SHA256   string `json:"sha256"`
}

// Result of a build.
type Result struct {
	Manifest Manifest
	Server   []byte
	Client   []byte
}

func tableRules(fd protoreflect.FieldDescriptor) *configv1.TableRules {
	opts, _ := fd.Options().(*descriptorpb.FieldOptions)
	if opts == nil || !proto.HasExtension(opts, configv1.E_Table) {
		return &configv1.TableRules{}
	}
	return proto.GetExtension(opts, configv1.E_Table).(*configv1.TableRules)
}

func fieldRules(fd protoreflect.FieldDescriptor) *configv1.FieldRules {
	opts, _ := fd.Options().(*descriptorpb.FieldOptions)
	if opts == nil || !proto.HasExtension(opts, configv1.E_Field) {
		return nil
	}
	return proto.GetExtension(opts, configv1.E_Field).(*configv1.FieldRules)
}

// LoadDescriptors reads a FileDescriptorSet (protoc --include_imports
// --descriptor_set_out) and returns its files.
func LoadDescriptors(path string) (*protoregistry.Files, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	var set descriptorpb.FileDescriptorSet
	if err := proto.Unmarshal(raw, &set); err != nil {
		return nil, fmt.Errorf("descriptor set: %w", err)
	}
	// Re-parse options so the grea.config.v1 extensions resolve to typed values.
	for _, f := range set.File {
		if err := reparseOptions(f); err != nil {
			return nil, err
		}
	}
	return protodesc.NewFiles(&set)
}

func reparseOptions(f *descriptorpb.FileDescriptorProto) error {
	var walk func(msgs []*descriptorpb.DescriptorProto) error
	walk = func(msgs []*descriptorpb.DescriptorProto) error {
		for _, m := range msgs {
			for _, fld := range m.Field {
				if fld.Options == nil {
					continue
				}
				raw, err := proto.Marshal(fld.Options)
				if err != nil {
					return err
				}
				opts := &descriptorpb.FieldOptions{}
				if err := (proto.UnmarshalOptions{Resolver: protoregistry.GlobalTypes}).Unmarshal(raw, opts); err != nil {
					return err
				}
				fld.Options = opts
			}
			if err := walk(m.NestedType); err != nil {
				return err
			}
		}
		return nil
	}
	return walk(f.MessageType)
}

// Build reads the data directory for root and produces both bundles.
func Build(files *protoregistry.Files, root string, dataDir string) (*Result, error) {
	d, err := files.FindDescriptorByName(protoreflect.FullName(root))
	if err != nil {
		return nil, fmt.Errorf("root message %s: %w", root, err)
	}
	md, ok := d.(protoreflect.MessageDescriptor)
	if !ok {
		return nil, fmt.Errorf("%s is not a message", root)
	}
	types := dynamicpb.NewTypes(files)
	msg := dynamicpb.NewMessage(md)
	var problems []string
	fields := md.Fields()
	for i := 0; i < fields.Len(); i++ {
		fd := fields.Get(i)
		if !fd.IsList() || fd.Kind() != protoreflect.MessageKind {
			problems = append(problems, fmt.Sprintf("root field %s must be a repeated message (a table)", fd.Name()))
			continue
		}
		path := filepath.Join(dataDir, string(fd.Name())+".json")
		raw, err := os.ReadFile(path)
		if errors.Is(err, os.ErrNotExist) {
			problems = append(problems, fmt.Sprintf("table %s: missing %s", fd.Name(), path))
			continue
		}
		if err != nil {
			return nil, err
		}
		var rows []json.RawMessage
		if err := json.Unmarshal(raw, &rows); err != nil {
			problems = append(problems, fmt.Sprintf("table %s: the source must be a JSON array of rows: %v", fd.Name(), err))
			continue
		}
		list := msg.Mutable(fd).List()
		for n, r := range rows {
			row := dynamicpb.NewMessage(fd.Message())
			if err := (protojson.UnmarshalOptions{Resolver: types}).Unmarshal(r, row); err != nil {
				problems = append(problems, fmt.Sprintf("table %s row %d: %v", fd.Name(), n+1, err))
				continue
			}
			list.Append(protoreflect.ValueOfMessage(row))
		}
	}
	if len(problems) == 0 {
		problems = append(problems, check(msg)...)
	}
	if len(problems) > 0 {
		sort.Strings(problems)
		return nil, errors.New("configuration check failed:\n  " + strings.Join(problems, "\n  "))
	}
	server := proto.Clone(msg)
	client := proto.Clone(msg)
	for i := 0; i < fields.Len(); i++ {
		fd := fields.Get(i)
		switch tableRules(fd).GetAudience() {
		case configv1.Audience_AUDIENCE_SERVER:
			client.ProtoReflect().Clear(fd)
		case configv1.Audience_AUDIENCE_CLIENT:
			server.ProtoReflect().Clear(fd)
		}
	}
	stripServerOnly(client.ProtoReflect())
	det := proto.MarshalOptions{Deterministic: true}
	sb, err := det.Marshal(server)
	if err != nil {
		return nil, err
	}
	cb, err := det.Marshal(client)
	if err != nil {
		return nil, err
	}
	man := Manifest{SchemaVersion: 1, Root: root, ServerVersion: digest(sb), ClientVersion: digest(cb), Tables: map[string]Table{}}
	for i := 0; i < fields.Len(); i++ {
		fd := fields.Get(i)
		one := dynamicpb.NewMessage(md)
		one.Set(fd, msg.Get(fd))
		raw, _ := det.Marshal(one)
		man.Tables[string(fd.Name())] = Table{Rows: msg.Get(fd).List().Len(), Audience: tableRules(fd).GetAudience().String(), SHA256: digest(raw)}
	}
	return &Result{Manifest: man, Server: sb, Client: cb}, nil
}

func digest(b []byte) string {
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}

// check validates keys, references, ranges and required fields.
func check(root protoreflect.Message) []string {
	var problems []string
	md := root.Descriptor()
	keys := map[string]map[string]bool{}
	fields := md.Fields()
	for i := 0; i < fields.Len(); i++ {
		fd := fields.Get(i)
		key := tableRules(fd).GetKey()
		if key == "" {
			continue
		}
		kf := fd.Message().Fields().ByName(protoreflect.Name(key))
		if kf == nil || kf.IsList() || kf.Kind() == protoreflect.MessageKind {
			problems = append(problems, fmt.Sprintf("table %s: key %q is not a scalar field of the row", fd.Name(), key))
			continue
		}
		set := map[string]bool{}
		list := root.Get(fd).List()
		for n := 0; n < list.Len(); n++ {
			v := scalarKey(list.Get(n).Message().Get(kf))
			if set[v] {
				problems = append(problems, fmt.Sprintf("table %s row %d: duplicate key %s=%s", fd.Name(), n+1, key, v))
			}
			set[v] = true
		}
		keys[string(fd.Name())] = set
	}
	for i := 0; i < fields.Len(); i++ {
		fd := fields.Get(i)
		list := root.Get(fd).List()
		for n := 0; n < list.Len(); n++ {
			problems = append(problems, checkRow(list.Get(n).Message(), fmt.Sprintf("table %s row %d", fd.Name(), n+1), keys)...)
		}
	}
	return problems
}

func scalarKey(v protoreflect.Value) string { return fmt.Sprint(v.Interface()) }

func checkRow(row protoreflect.Message, where string, keys map[string]map[string]bool) []string {
	var problems []string
	fields := row.Descriptor().Fields()
	for i := 0; i < fields.Len(); i++ {
		fd := fields.Get(i)
		r := fieldRules(fd)
		values := []protoreflect.Value{}
		if fd.IsList() {
			l := row.Get(fd).List()
			for j := 0; j < l.Len(); j++ {
				values = append(values, l.Get(j))
			}
		} else if row.Has(fd) || r != nil {
			values = append(values, row.Get(fd))
		}
		for _, v := range values {
			if fd.Kind() == protoreflect.MessageKind && !fd.IsMap() {
				problems = append(problems, checkRow(v.Message(), where+"."+string(fd.Name()), keys)...)
				continue
			}
			if r == nil {
				continue
			}
			if r.Required && !fd.IsList() && !row.Has(fd) {
				problems = append(problems, fmt.Sprintf("%s: %s is required", where, fd.Name()))
			}
			if n, ok := asInt(fd, v); ok {
				if r.HasMin && n < r.Min || r.HasMax && n > r.Max {
					problems = append(problems, fmt.Sprintf("%s: %s=%d outside [%s, %s]", where, fd.Name(), n, bound(r.HasMin, r.Min), bound(r.HasMax, r.Max)))
				}
			}
			if r.Ref != "" && row.Has(fd) || r.Ref != "" && fd.IsList() {
				set, ok := keys[r.Ref]
				if !ok {
					problems = append(problems, fmt.Sprintf("%s: %s references unknown keyed table %q", where, fd.Name(), r.Ref))
				} else if !set[scalarKey(v)] {
					problems = append(problems, fmt.Sprintf("%s: %s=%v is not a key of %s", where, fd.Name(), v.Interface(), r.Ref))
				}
			}
		}
	}
	return problems
}

func bound(has bool, v int64) string {
	if !has {
		return "∞"
	}
	return fmt.Sprint(v)
}

func asInt(fd protoreflect.FieldDescriptor, v protoreflect.Value) (int64, bool) {
	switch fd.Kind() {
	case protoreflect.Int32Kind, protoreflect.Int64Kind, protoreflect.Sint32Kind, protoreflect.Sint64Kind, protoreflect.Sfixed32Kind, protoreflect.Sfixed64Kind:
		return v.Int(), true
	case protoreflect.Uint32Kind, protoreflect.Uint64Kind, protoreflect.Fixed32Kind, protoreflect.Fixed64Kind:
		return int64(v.Uint()), true
	}
	return 0, false
}

// stripServerOnly clears server-only fields everywhere in m.
func stripServerOnly(m protoreflect.Message) {
	m.Range(func(fd protoreflect.FieldDescriptor, v protoreflect.Value) bool {
		if r := fieldRules(fd); r != nil && r.ServerOnly {
			m.Clear(fd)
			return true
		}
		if fd.Kind() == protoreflect.MessageKind && !fd.IsMap() {
			if fd.IsList() {
				l := v.List()
				for i := 0; i < l.Len(); i++ {
					stripServerOnly(l.Get(i).Message())
				}
			} else {
				stripServerOnly(v.Message())
			}
		}
		return true
	})
}

// Write stores a build: server.bundle, client.bundle, manifest.json.
func Write(dir string, r *Result) error {
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return err
	}
	man, err := json.MarshalIndent(r.Manifest, "", " ")
	if err != nil {
		return err
	}
	for name, body := range map[string][]byte{"server.bundle": r.Server, "client.bundle": r.Client, "manifest.json": append(man, '\n')} {
		if err := os.WriteFile(filepath.Join(dir, name), body, 0o644); err != nil {
			return err
		}
	}
	return nil
}

// Load reads a bundle into msg (a generated root message) after checking it
// against the manifest. which is "server" or "client". It returns the
// manifest; Manifest.ClientVersion is the module's ConfigVersion.
func Load(dir, which string, msg proto.Message) (Manifest, error) {
	var man Manifest
	raw, err := os.ReadFile(filepath.Join(dir, "manifest.json"))
	if err != nil {
		return man, err
	}
	if err := json.Unmarshal(raw, &man); err != nil {
		return man, err
	}
	if string(msg.ProtoReflect().Descriptor().FullName()) != man.Root {
		return man, fmt.Errorf("bundle root is %s, not %s", man.Root, msg.ProtoReflect().Descriptor().FullName())
	}
	body, err := os.ReadFile(filepath.Join(dir, which+".bundle"))
	if err != nil {
		return man, err
	}
	want := man.ServerVersion
	if which == "client" {
		want = man.ClientVersion
	}
	if digest(body) != want {
		return man, errors.New(which + " bundle does not match its manifest")
	}
	return man, proto.Unmarshal(body, msg)
}
