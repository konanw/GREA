// Command grea-config builds game configuration bundles (see package configpack).
//
//	grea-config build -descriptors <set.pb> -root <message> -data <dir> -out <dir>
//
// The descriptor set comes from protoc --include_imports --descriptor_set_out.
// It prints the manifest as JSON and exits 1 with the check report on failure.
package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"os"

	"github.com/konanw/GREA/tools/server-go/framework/configpack"
)

func main() {
	if len(os.Args) < 2 || os.Args[1] != "build" {
		fmt.Fprintln(os.Stderr, "usage: grea-config build -descriptors <set.pb> -root <message> -data <dir> -out <dir>")
		os.Exit(2)
	}
	fs := flag.NewFlagSet("build", flag.ExitOnError)
	descriptors := fs.String("descriptors", "", "FileDescriptorSet with imports")
	root := fs.String("root", "", "root message full name")
	data := fs.String("data", "", "directory of <table>.json sources")
	out := fs.String("out", "", "output directory")
	_ = fs.Parse(os.Args[2:])
	if *descriptors == "" || *root == "" || *data == "" || *out == "" {
		fs.Usage()
		os.Exit(2)
	}
	files, err := configpack.LoadDescriptors(*descriptors)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	result, err := configpack.Build(files, *root, *data)
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	if err := configpack.Write(*out, result); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	_ = json.NewEncoder(os.Stdout).Encode(result.Manifest)
}
